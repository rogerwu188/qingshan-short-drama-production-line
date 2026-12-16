#!/usr/bin/env python3
"""One automatic fix round after the independent final review (line owner 2026-11-20: "不要等我了，我自己看不过来").

Episodes never stop and wait for the line owner on quality.  When the S7 final review comes back REJECT_RECUT, or
with confirmed must-check DEFECTs (nalu_qa_defect_checklist / the Gemini A/V pass confirmed by the Codex reviewer),
the engine runs exactly ONE fix round before release, then one more final review, and proceeds whatever that second
verdict is (``NALU_FINAL_FIX_ROUNDS``, default 1; 0 disables; values above 1 are clamped to 1 -- never a loop).

Each confirmed finding is mapped to one fix class:

* ``FREE_S7`` -- re-cut / re-mix with the existing S7 tools, zero credits:
    STATIC_SHOT_SPLIT     an over-long static shot is split with a cutaway from a neighbouring SILENT unit's unused
                          frames (unit_recut plan; the unit's own sound runs on), else with a punch-in on its second
                          half -- only at line boundaries, never into pieces under the minimum shot (s7_edit_invariants)
    EDIT_FRAGMENT         the post-S7 measurement (or a reviewer) found fragments under the minimum shot, a speaker
                          on screen who does not speak, or a line cut off at the cut -> S7 re-edit with a longer
                          minimum shot / pacing floor and a wider tail guard (s7_edit_invariants)
    AUDIO_SMOOTHING       audio-bed RMS jump / loudness window too hot -> longer equal-power cut crossfades
    BGM_FADES             music starting / stopping abruptly -> longer cue fades and a longer minimum cue
                          (bgm_cue_shaping)
    SUBTITLE_WRAP         a bad caption wrap -> long lines become sequential cues (--split-long-captions)
    DIALOGUE_TAIL_GUARD   a clipped line tail -> a wider tail guard and post-line beat (dialogue_tail_guard)
* ``PAID_S6_REDO`` -- one re-render of a named unit, only for defects a re-render can plausibly fix:
    BURNED_TEXT (QA-BURNED-TEXT), COSTUME_IDENTITY (costume / identity colour mismatch; the identity card's colours
    are pinned into the redo prompt), FACE_DRIFT (face drift / wrong face) and SKIN_SHEEN (QA-SKIN-SHEEN-DRIFT: oily /
    sweaty / over-sharpened skin, wet hair; 2026-11-20 -- the redo opens on the normalised tail frame and carries the
    matte-skin sentence).  At most one redo per unit in the
    round, through every existing S6 gate (budget ledger and episode cap, D-11, the paid order, the durable store,
    the stale-binding guard).  The round's planned spend is capped by ``NALU_FINAL_FIX_BUDGET_CREDITS`` (default 45)
    and the episode headroom; when they do not cover every redo, burned text goes first, then costume / identity,
    then face drift, then skin sheen, then hands (HAND_ARTIFACT, multi-pass Gemini QA-HAND-ARTIFACT), each by
    on-screen duration.
* ``RECORD_ONLY`` -- pacing, story, length shortfall, voice collision, ASR mismatch, look-alike cast, letterbox,
  oversized mask and anything else: recorded in ``final_fix_round.json`` and the S8 summary, never acted on.

v2 (2026-11-20, first real run E18 on device 1101):

* findings are DEDUPED (same kind, window +-1 s) across the checklist, confirmed-Gemini and reviewer-problem paths
  before planning and counting (:func:`dedupe`); wording that names model-burned text is BURNED_TEXT on any path
  (:func:`strong_kind`), as is face drift / identity swap / skin sheen wording under a record-only item;
* a BURNED_TEXT redo take is measured with the S6 detector and retried up to twice with an escalated request
  (retry-indexed clean-picture sentence + 1-2 % crop/scale jitter of @Image1 at a new JPEG quality) inside the
  round's budget, keeping the best take (:func:`plan_burn_retry`, :func:`round_budget_left`);
* after the second review every first finding is RESOLVED / PERSISTS / UNVERIFIED and the second review's NEW
  findings are listed (:func:`reconcile`); "unresolved" = PERSISTS + NEW;
* a speaker / voice gender mismatch (VOICE_GENDER_MISMATCH) is checked against the unit's speaker_voice_contract
  (:func:`voice_assignment_check`, the voice's gender from voice_gender.py): a mapping / casting bug is reported and
  recorded, never redone (the same reference would voice it the same way; the S4 casting check recasts it for the
  next episode); with a consistent contract it is a paid redo (2026-11-20, last in PAID_KINDS) carrying the
  own-voice sentence;
* a clipped tail that survives the wider guard gets its measured cause (:func:`tail_cut_cause`).

v3 (2026-11-21, JA-01 anime E04 on device 1485: both reviews flagged a character model sheet drawn as the picture (P0)
and two stacked identical subtitle lines (H3 burned the line under ours), yet the round redid six other units):

* findings are classified on their CONTENT (note + evidence), not only the class label: a picture showing a character
  reference / setting sheet, turnaround, three-view, 设定图 / 三视图 / 立绘 / model sheet or duplicated copies of a
  character is REFERENCE_SHEET_LEAK (paid redo; the submitter sends each identity sheet as its front-view crop,
  tools/h3_reference_sheet_guard.py) whatever the class; two stacked identical / near-identical subtitle lines,
  a duplicated / ghost caption, 字幕重复叠加 are BURNED_TEXT (the model's line under ours) even under
  QA-SUBTITLE-WRAP (:func:`sheet_leak_text`, :func:`stacked_subtitle_text`);
* paid redos are ranked by SEVERITY first (P0 > P1 > P2 > P3; a finding without one counts as P1), then by the
  kind order, then by the defect's on-screen seconds (:func:`plan_paid`): a P0 is redone before anything else that
  competes for the budget;
* S6 burned-text / sheet-leak retries that stayed UNRESOLVED (``s6_burn_unresolved`` of the must-check list) join the
  round as findings of their unit (source S6_UNRESOLVED; never a trigger on their own -- except, from v5, burned
  text in our subtitle band that stacks with our caption).

v5 (2026-11-22, JA-01 E07 on device 1485: H3 burned 「言わないでくださいまし！」 into VU-004, S6 retries stayed
UNRESOLVED, S7 drew our copy of the line just above it, the final review flagged only another burn and the round did
not redo VU-004):

* the S6 rows no longer depend on the must-check list file alone: nalu_pipeline reads them from the S6 wave state when
  the list is missing, bound to another cut or written without them (as S8 already did);
* an in-band burned line that IS the cue's line is suppressed in S7 (build_burnin_subtitles, free) and joins as P2;
  any other in-band burned text stacks with our caption: P1 and a TRIGGER of the round on its own;
* the post-S7 OCR of the final cut's caption band (av_evidence_pack ``stacked_subtitle_runs``: two rows saying the
  same line) joins as BURNED_TEXT P1 at its window, a trigger too (:func:`stacked_subtitle_findings`).

v4 (2026-11-21, KO E05 on device ...0080: "the camera shakes along with a character's small movements -- the person
AND the background move together"):

* CAMERA_WOBBLE (QA-CAMERA-WOBBLE, or wording "background moves with the actor" / 镜头晃 / 背景跟着动 under any item)
  is a paid redo carrying the steady-camera sentence, ranked right after the P0 classes (burned text, reference
  sheet); an S6 wobble retry that stayed unresolved and was not stabilised in S7 (``s6_wobble_unresolved``) joins
  the round as a P2 finding of its unit.

v6 (2026-11-23, device 1101 E24: everything shipped although the delivered shots did not match the plan -- wrong
locations, reversed roles, invented people, missing beats, 56 s against a 110 s brief):

* the multi-pass review's pass D answers per unit whether the PLANNED content was delivered (gemini_review_passes
  ``plan_parity``, kept by the must-check list); a NO unit is a PLAN_MISMATCH finding of its unit (paid redo carrying
  the plan sentence, ranked with the P0 classes) and a P0 NO is a TRIGGER of the round on its own
  (:func:`plan_parity_findings`); a planned unit missing from the cut is recorded (a redo cannot put it back);
* the record carries the OBJECTIVE defects left at release -- runtime vs target, unresolved burned text, stray
  voices in planned-silent units, plan NO units (:func:`objective_defects`) -- and the release policy
  (:func:`release_policy`; owner 2026-11-23, option iii: ``release_block_objective_defects`` ON, scoped to
  RELEASE_BLOCK_CLASSES = runtime < 0.85 x target and unresolved burned text that is not ACCEPT_CORRECT).  A hold
  never stalls the line: RELEASE_HELD:<classes> is recorded, the X2C publisher skips the episode, it is queued as a
  redo candidate and production moves on to the next episode.

v7 (2026-11-27, device 1101 E29: one unit, VU-013, still burned after the redo and its retries held a ~280-credit
episode RELEASE_HELD:BURN_UNRESOLVED):

* burn escalation -- a unit still BURNED when its retries end gets ONE more take with changed INPUTS, not words:
  @Image1 is a fresh gpt-image-2 Img2Img re-render of the unit's start frame (:data:`CLEAN_FRAME_PROMPT`, ~1.4
  credits; the lab's burn bisect 2026-11-26: references that never came from burned / subtitled footage gave 0 burned
  renders), sent instead of the perturbed burned-chain frame, with the unit's voice anchor (checked, recorded) and its
  stamped prompt format (OFFICIAL_REF_V1 when the compile stamped it).  Cap: one per unit, and
  ``NALU_FINAL_FIX_BURN_ESCALATION_CREDITS`` (default 15) per episode for clean frames + takes together
  (:func:`plan_burn_escalation`); the best take of all is kept;
* a kept final-fix take still burned ONLY inside our subtitle band (:func:`confined_band`) goes through the existing
  S7 strict burned-line check (build_burnin_subtitles --avoid-bands, #303): ACCEPT_CORRECT (the burned line is
  exactly our line, steady) suppresses our duplicate cue and the burn no longer holds the release
  (``objective_defects(burn_verdicts=...)``); anything else keeps the hold.  No blur, no mask.

v8 (owner decision 2026-11-30, 0899 E20 held RELEASE_HELD:BURN_UNRESOLVED for VU-014 and VU-024):

* rule A -- H3 burned a correct, verbatim contiguous PART of the unit's own line (>= 4 CJK chars / >= 2 English words
  after T->S, punctuation / case folding and contraction expansion; subtitle_text_match.partial_line_piece) in / next
  to our subtitle band: ACCEPT_PARTIAL -- our FULL cue is kept (never suppressed), the burn does not hold the release
  and is recorded as an accepted cosmetic defect (``accepted_cosmetic_defects``).  The exact whole line keeps
  ACCEPT_CORRECT (our duplicate dropped);
* rule B -- writing on a PROP (book cover / pages, plaque / sign, letter, scroll, label: on an object's surface, not a
  screen-aligned caption) is not burned text for the hold, even garbled: PROP_TEXT from the kept take's detection
  hits (:func:`hits_text_class`: whole-frame reads only, none screen-aligned, vertical or a declared text prop) and /
  or the reviewers' ``text_class`` / wording (:func:`reviewer_text_class`); a caption-band hit or a line match, a
  reviewer's CAPTION / OVERLAY, or an unclassified confirmed burn with unknown geometry keep the hold.
* a held episode is re-decided under the current rules by ``nalu_pipeline.py release-reevaluate --episode <EP>
  [--apply]`` (free; lifts the hold only when no blocking class is left; the heartbeat then publishes it).

v9 (owner rule 2026-12-04, 焚骨宴 E01 on device ...0301: the S7 lock-off warp turned the 「你们自己掂量」 shot 「油腻」 and
moved the caption H3 had burned into it):

* a visibly smeared ("油腻") unit or visibly drifting subtitles / on-screen text is REDONE in this round and never
  released as is under the default terms (it is not a release hold).  Measured for free on the cut
  (processing_artifact_check via the must-check list's ``processing_artifacts``; reviewer item
  QA-PROCESSING-ARTIFACT): a unit our per-clip motion processing re-rendered (lock-off / smooth / wobble
  stabilisation, push-in compensation) -> PROCESSING_ARTIFACT, a FREE re-render of that unit without the processing
  (``NALU_S7_NO_MOTION_PROCESSING_UNITS``); drift on a unit nobody processed -> BURNED_TEXT (the model's caption moves
  in its own take: the paid redo).  Both are P1 and TRIGGERS of the round (:func:`processing_artifact_findings`);
  a reviewer's 「油腻」 on a processed unit adds the free re-render to the paid skin-sheen redo
  (:func:`route_processing`).

v10 (owner rule 2026-12-04 applied to the model's own take, 焚骨宴 E03 on device ...0301, 2026-12-05: the second review
still showed 「面部有明显的塑料感反光和过度锐化」 on seven units and 「字幕发生形变并出现乱码」 on two; the round had redone
three units for PLAN_MISMATCH and skipped the sheen unit VU-008 for BUDGET_CAP with an episode headroom of 1125):

* a plastic / waxy / oily / over-sharpened face or skin is the owner's 「油腻」 class whatever rendered it -- our
  processing (the free re-render, v9) or H3 itself (the paid redo).  Every SKIN_SHEEN finding of a reviewer, a
  confirmed Gemini finding or a score-report problem is an OWNER REDO (``owner_redo``, P1 at least, a trigger:
  :func:`mark_owner_redo`); so is model-burned text the reviewers saw deform, garble, flicker or drift on screen
  (it reads as a wrong burn: the burn redo path).  The free S6 skin-sheen measurement (``S6_SKIN_SHEEN`` flags of the
  must-check list, start frame vs take: specular share / Laplacian / local contrast of the face region) joins as a
  SKIN_SHEEN finding of its unit (:func:`sheen_measured_findings`): P2 on its own, an owner redo when a reviewer or
  Gemini confirmed 「油腻」 anywhere in the same cut (the reviewers sample a few shots; the detector covers the units);
* owner redos are planned FIRST, from their own reserve ``NALU_FINAL_FIX_OWNER_REDO_CREDITS`` (default 60) and then
  the round's budget, inside the episode headroom (:func:`plan_paid`); an owner redo the money still does not cover
  is recorded ``OWNER_REDO_UNFUNDED`` (``owner_redo_unfunded`` of the record, the series redo backlog) -- never
  "accepted under default terms";
* the SKIN_SHEEN redo sentence asks for natural skin texture with fine pores, no beauty smoothing or retouching and a
  soft fine film grain (the matte-only wording came back plastic on E03 VU-003).

v11 (owner 2026-12-07, 焚骨宴 E06 on device ...0301: the second Gemini review re-watched the whole 121 s cut with four
Pro passes, 60 credits, after a round that redid 6 of 10 units):

* the second review is FOCUSED (:func:`second_review_scope`, ``NALU_GEMINI_SECOND_REVIEW=full`` restores the old
  one): pass A watches one montage of the redone / re-rendered units (B joins for an identity / costume redo, D for a
  PLAN_MISMATCH redo), C re-listens to the whole episode when the round re-mixed, E re-watches the ending.  The first
  review is unchanged; oily / deformed-burn owner redos are redone units, so they are re-checked.  A whole-cut free
  fix (re-edit, caption re-wrap) or a montage near the whole cut keeps the full second review;
* :func:`reconcile` with that scope: a first finding the focused review did not re-watch (unchanged unit) PERSISTS
  (``carried`` NOT_RE_REVIEWED_UNCHANGED) instead of being "resolved" by absence.

v12 (owner rule B 2026-12-11, 焚骨宴 E08/E09 on device ...0301: E09 spent ~74 credits on 5 oily owner redos, three of
them only the S6 OVER_SHARPENED measurement of a unit the Q2 reviewer had passed; after the redo sentence Q2 still saw
P2 油光 on three of the five):

* only a CLEARLY bad 「油腻」 unit is an owner redo (:func:`oily_clearly_bad`): its SKIN_SHEEN finding carries at least
  two independent signals and at least one is a picture judgement -- a final reviewer / confirmed Gemini finding, the
  S6 Q2 P1 judgement (``S6_Q2_OILY_OWED``) -- the S6 sheen measurement of the unit counts as the second signal only;
* a MILD one (the measurement alone, one judgement alone) is recorded and accepted under the default terms
  (``oily_mild_accepted``, RECORD_ONLY, no paid redo of any budget) -- never a hold, never ``OWNER_REDO_UNFUNDED``.

v13 (owner 2026-12-14, 焚骨宴 E12 de-shine A/B, 「按照你推荐的做吧」): oily faces are fixed by the free S7 face de-shine
(tools/face_deshine.py, medium strength) -- paid 油腻 redos fixed 1 of 21 units, a lighting prompt changed nothing:

* every SKIN_SHEEN finding, mild or clearly bad, is RECORDED (``oily_deshine_handled``, ``redo_skipped``
  DESHINE_HANDLED, P3, never a trigger, never an owner redo, never OWNER_REDO_UNFUNDED); a unit redone for another
  reason carries the SKIN_SHEEN sentence along for free (:func:`ride_along_kinds`);
* revert: ``NALU_OILY_PAID_REDO=1`` restores the v12 rule (OILY_BAR_V1).

Pure functions (no I/O except :func:`write_record`); nalu_pipeline wires them into S7 / S6 / S8.
"""
from __future__ import annotations

import json
import os
import re
from pathlib import Path
from typing import Any, Callable, Iterable

SCHEMA = "nalu.final_fix_round.v1"
REDO_SCHEMA = "nalu.final_fix_redo.v1"
SETTINGS_SCHEMA = "nalu.final_fix_s7_settings.v1"
RECORD_NAME = "final_fix_round.json"
TASK_FIELD = "h3_final_fix"

BUDGET_ENV = "NALU_FINAL_FIX_BUDGET_CREDITS"
DEFAULT_BUDGET = 45
#: owner rule 2026-12-04 (v10): the reserve owner redos (「油腻」 faces, deformed / drifting burned text) are planned from
#: before the round's budget -- the per-episode bound of the round is DEFAULT_BUDGET + DEFAULT_OWNER_BUDGET
OWNER_BUDGET_ENV = "NALU_FINAL_FIX_OWNER_REDO_CREDITS"
DEFAULT_OWNER_BUDGET = 60
OWNER_REDO_UNFUNDED = "OWNER_REDO_UNFUNDED"
ROUNDS_ENV = "NALU_FINAL_FIX_ROUNDS"
DEFAULT_ROUNDS = 1

FREE = "FREE_S7"
PAID = "PAID_S6_REDO"
RECORD = "RECORD_ONLY"

FREE_KINDS = ("STATIC_SHOT_SPLIT", "AUDIO_SMOOTHING", "BGM_FADES", "SUBTITLE_WRAP", "DIALOGUE_TAIL_GUARD",
              "EDIT_FRAGMENT", "PROCESSING_ARTIFACT")
PAID_KINDS = ("BURNED_TEXT", "REFERENCE_SHEET_LEAK", "PLAN_MISMATCH", "EXTRA_SPEECH", "CAMERA_WOBBLE", "SILENT_MOUTH", "COSTUME_IDENTITY", "FACE_DRIFT", "SKIN_SHEEN", "HAND_ARTIFACT", "VOICE_GENDER_MISMATCH")
#: owner order when the round's budget does not cover every paid redo
PAID_PRIORITY = {kind: rank for rank, kind in enumerate(PAID_KINDS)}

#: QA-* / Gemini item -> fix kind (LOOK-DRIFT and OTHER are classified on their text)
ITEM_KIND = {
    "QA-BURNED-TEXT": "BURNED_TEXT",
    "QA-REFERENCE-SHEET-LEAK": "REFERENCE_SHEET_LEAK",
    # 2026-11-23 (device 1101 E24): the unit did not deliver its planned content (pass D unit_parity NO)
    "QA-PLAN-MISMATCH": "PLAN_MISMATCH",
    # 2026-11-21 (KO E05, device ...0080): the set moves with the actor on a locked-off shot -> one paid redo with the
    # locked-off sentence (below the P0 classes)
    "QA-CAMERA-WOBBLE": "CAMERA_WOBBLE",
    "QA-DIALOGUE-TAIL-CUT": "DIALOGUE_TAIL_GUARD",
    "QA-EDIT-FRAGMENT": "EDIT_FRAGMENT",
    "QA-SUBTITLE-WRAP": "SUBTITLE_WRAP",
    "QA-BGM-DISCONTINUOUS": "BGM_FADES",
    "QA-SKIN-SHEEN-DRIFT": "SKIN_SHEEN",
    # owner 2026-12-04 (焚骨宴 E01 VU-005): a unit smeared / text moved by our per-clip processing -> re-rendered
    # without it (free); drift on an unprocessed unit is re-routed to BURNED_TEXT (route_processing)
    "QA-PROCESSING-ARTIFACT": "PROCESSING_ARTIFACT",
    # 2026-11-24 (KO E01 0:39, device ...1437): lips moving with no sound (S7 muted the voice of a unit with no line)
    "QA-SILENT-MOUTH": "SILENT_MOUTH",
    # 1205 E17 2026-11-29: unscripted words (the prompt's prose read aloud) or a planned sentence missing
    "QA-EXTRA-SPEECH": "EXTRA_SPEECH",
    "QA-OVERSIZED-MASK": "MASK",
    "QA-LOOKALIKE-CAST": "LOOKALIKE",
    "LETTERBOX": "LETTERBOX",
    # multi-pass Gemini review classes (gemini_review_passes.py, 2026-11-20).  Picture defects a re-render can fix
    # -> paid redo; sound -> free S7 re-mix where a tool exists, else record; continuity / AI artefacts a redo
    # cannot target reliably and every CRAFT-* (direction, pacing, story) -> record + knowledge base
    "QA-FACE-ARTIFACT": "FACE_DRIFT",
    "QA-IDENTITY-MISMATCH": "FACE_DRIFT",
    "QA-HAND-ARTIFACT": "HAND_ARTIFACT",
    "QA-BODY-MORPH": "AI_ARTIFACT",
    "QA-OBJECT-POP": "AI_ARTIFACT",
    "QA-FLICKER": "AI_ARTIFACT",
    "QA-PHYSICS": "AI_ARTIFACT",
    "QA-PROP-CONTINUITY": "CONTINUITY",
    "QA-LIGHTING-CONTINUITY": "CONTINUITY",
    "QA-POSITION-CONTINUITY": "CONTINUITY",
    # 2026-11-30 (1205 E18): recorded, never a paid redo -- the pre-video storyboard review (S5) is where a wrong
    # place is fixed cheaply; on the cut it goes to the knowledge base
    "QA-LOCATION-CONSISTENCY": "CONTINUITY",
    "QA-STORY-CONTINUITY": "STORY",
    "QA-LIPSYNC": "ASR_MISMATCH",
    "QA-VOICE-INCONSISTENT": "VOICE",
    "QA-WRONG-SPEAKER": "VOICE",
    "QA-VOICE-GENDER": "VOICE_GENDER_MISMATCH",
    "CRAFT-ACTING-MONOTONY": "ACTING_MONOTONY",
    "QA-LOUDNESS-JUMP": "AUDIO_SMOOTHING",
    "QA-AUDIO-ARTIFACT": "AUDIO_SMOOTHING",
    "QA-SFX": "SFX",
    "CRAFT-PACING": "PACING",
    "CRAFT-SHOT-GRAMMAR": "SHOT_GRAMMAR",
    "CRAFT-BEAT-MISSED": "STORY",
    "CRAFT-CLARITY": "STORY",
    "CRAFT-OPENING-HOOK": "HOOK",
    "CRAFT-ENDING-HOOK": "HOOK",
    "CRAFT-EMOTION": "EMOTION",
    "CRAFT-SUBTITLE-READABILITY": "SUBTITLE_READABILITY",
}

#: (kind, keywords) in priority order; the first match wins.  Lower-case English + Chinese.
KEYWORDS: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("LOOKALIKE", ("look alike", "lookalike", "look-alike", "same face as", "长得一样", "长得几乎一样", "撞脸")),
    ("BURNED_TEXT", ("burned-in", "burnt-in", "burned text", "burned caption",
                     "burned subtitle", "on-screen text", "onscreen text", "stray text", "garbled text",
                     "stray caption", "second subtitle", "text overlay", "stray glyph", "烧进", "烧录", "烧入",
                     "画面里的字", "画面文字", "乱码", "多余字幕", "多出一行字", "模型字幕", "字幕重影")),
    ("PROCESSING_ARTIFACT", ("subtitle drift", "subtitles drift", "caption drift", "captions drift",
                             "subtitle moves", "subtitles move", "caption moves", "captions move", "subtitle wobble",
                             "subtitle slides", "text drifts", "waxy", "smeared", "smeary", "over-smoothed",
                             "oversmoothed", "plastic look", "字幕漂", "字幕飘", "字幕晃", "字幕抖", "字幕跳",
                             "字幕在动", "字幕移动", "字幕位置变", "文字漂", "文字在动", "涂抹感", "蜡像", "塑料感",
                             "过度平滑", "糊成一片")),
    ("CAMERA_WOBBLE", ("camera wobble", "camera shake", "camera shakes", "frame shakes", "frame wobbles",
                       "background moves with", "background shifts with", "background sways", "jello", "rolling shutter",
                       "whole frame moves", "镜头晃", "镜头抖", "画面晃", "画面抖", "背景跟着", "背景也跟着",
                       "背景一起动", "背景晃", "果冻")),
    ("COSTUME_IDENTITY", ("costume", "wardrobe", "outfit", "clothing", "clothes", "garment", "identity colo",
                          "colour mismatch", "color mismatch", "changes colo", "different colo", "服装", "衣服",
                          "换装", "服色", "衣色", "戏服", "颜色不一致", "颜色变")),
    ("SKIN_SHEEN", ("oily", "greasy", "glossy skin", "shiny skin", "skin sheen", "sweaty", "wet hair",
                    "wet-looking hair", "over-sharpen", "oversharpen", "crunchy texture", "油光", "油腻", "抹了油",
                    "出油", "满脸汗", "冒汗", "头发湿", "湿发", "过锐", "锐化过度", "过度锐化")),
    ("FACE_DRIFT", ("face drift", "face changes", "face changed", "different face", "wrong face", "face swap",
                    "face does not match", "face doesn't match", "identity drift", "looks like a different",
                    "脸变", "换脸", "脸不一样", "长相变", "面部漂移", "不像同一个人", "五官变",
                    # in-shot identity swap (JA-01 anime E01 2026-11-20): the person on screen morphs into another
                    "transforms into", "turns into another", "turns into a different", "morphs into",
                    "becomes another character", "becomes a different character", "identity swap",
                    "变成另一个", "变成了另一个", "变成别人", "变成了别人")),
    ("ACTING_MONOTONY", ("same gesture", "repeated gesture", "stock gesture", "spread their hands", "spreads her hands",
                         "spreads his hands", "hands spread", "palms spread", "spread both hands",
                         "spreads both", "both hands outward", "both palms outward", "open-arm", "no gestures",
                         "without gestures", "stands stiff", "stiff while talking", "frozen while speaking",
                         "index finger", "raised finger", "raises a finger", "pointing gesture", "keeps pointing",
                         "same pointing", "竖起食指", "食指", "指指点点", "同一个手指",
                         "摊手", "同一个手势", "重复的手势", "手势重复", "动作单一", "说话时没有动作", "干站着", "僵着说话")),
    ("SUBTITLE_WRAP", ("wrap", "line break", "lone punctuation", "on its own line", "换行", "单独成行", "断行")),
    ("DIALOGUE_TAIL_GUARD", ("cut off", "clipped", "truncated", "last syllable", "tail cut", "no pause",
                             "cuts mid", "尾音", "被剪", "切断", "截断", "没有停顿", "没停顿")),
    ("EDIT_FRAGMENT", ("cuts too fast", "cut too fast", "cutting too fast", "cuts away too fast", "too many cuts",
                       "flash cut", "choppy edit", "choppy cut", "doesn't say anything", "does not say anything",
                       "says nothing before", "without speaking", "切得太快", "切太快", "切镜太快", "镜头太碎",
                       "剪得太碎", "一闪而过", "没说话就切", "不说话就切", "还没说话就")),
    ("BGM_FADES", ("bgm", "music", "配乐", "音乐", "背景乐")),
    ("AUDIO_SMOOTHING", ("rms", "loudness", "too loud", "too hot", "volume jump", "level jump", "audio jump",
                         "sudden loud", "louder", "quieter", "audio bed", "room tone", "响度", "音量", "忽大忽小",
                         "突然变响", "突然变大", "爆音", "底噪")),
    ("STATIC_SHOT_SPLIT", ("static shot", "static frame", "static image", "frozen", "freeze", "held too long",
                           "holds too long", "lingers", "定格", "静止", "画面不动", "镜头过长", "镜头太长",
                           "停留太久")),
    ("LETTERBOX", ("letterbox", "pillarbox", "black bar", "黑边")),
    ("MASK", ("blur box", "mask", "cover box", "遮挡", "模糊框")),
    ("VOICE", ("voice", "音色", "声线", "same speaker")),
    ("ASR_MISMATCH", ("lip", "asr", "transcri", "口型", "台词不", "对不上", "mismatch")),
    ("LENGTH", ("too short", "length", "runtime", "duration", "时长", "太短")),
    ("PACING", ("pacing", "pace", "slow", "rhythm", "drag", "节奏", "拖沓", "拖")),
    ("STORY", ("story", "plot", "motivation", "logic", "剧情", "逻辑", "故事")),
)

#: env overrides the re-run of S7 applies for each FREE kind (only where the operator has not set the name)
FREE_SETTINGS: dict[str, dict[str, str]] = {
    "AUDIO_SMOOTHING": {"NALU_S7_CUT_CROSSFADE_SECONDS": "0.16"},
    "BGM_FADES": {"NALU_BGM_MIN_CUE_SECONDS": "16", "NALU_BGM_FADE_SCALE": "1.6"},
    "SUBTITLE_WRAP": {"NALU_S7_SPLIT_LONG_CAPTIONS": "1"},
    # the default sentence-end guard is already 0.4 s (dialogue_tail_guard.SENTENCE_END_GUARD_SECONDS): widen past it
    "DIALOGUE_TAIL_GUARD": {"NALU_S7_TAIL_GUARD_SECONDS": "0.55", "NALU_S7_POST_LINE_BEAT_SECONDS": "0.7"},
    # S7 edit invariants 2 + 3 (owner 2026-11-21, E21): longer minimum shot, higher median pacing floor
    "EDIT_FRAGMENT": {"NALU_S7_MIN_SHOT_SECONDS": "1.5", "NALU_S7_MEDIAN_SHOT_FLOOR_SECONDS": "2.5"},
    # owner 2026-12-04: re-render without per-clip motion processing; the round narrows ALL to the finding units
    # (nalu_pipeline.s7_final_fix_round)
    "PROCESSING_ARTIFACT": {"NALU_S7_NO_MOTION_PROCESSING_UNITS": "ALL"},
}

STATIC_MIN_SPLIT_SECONDS = 4.0     # a cut shorter than this is not split
#: a cutaway is a motivated reaction: at least the reaction minimum (s7_edit_invariants.REACTION_MIN_SECONDS), never
#: the 0.8-1.5 s flash it used to be (owner 2026-11-21, E21: "1-2 s shots ... cuts away")
CUTAWAY_MIN_SECONDS = 1.5
CUTAWAY_MAX_SECONDS = 2.0
PUNCH_IN_FRAME = [0.1, 0.08, 0.8, 0.8]  # x, y, w, h of the second half's punch-in (unit_recut reframe)
GEMINI_MATCH_S = 1.5

#: prompt sentences of the paid redo (plain English, no digits, no all-caps labels: H3 voices labels)
SENTENCES = {
    "BURNED_TEXT": ("Nothing is written anywhere in the picture: no caption, subtitle, sign lettering or text of any "
                    "kind appears in any frame, and the spoken words are only heard."),
    "REFERENCE_SHEET_LEAK": ("The identity reference images only show who each person is: the picture is one "
                             "ordinary moment of the scene, with each person appearing once, and never shows a "
                             "character sheet, turnaround views, a face close-up inset or extra copies of anyone."),
    "PLAN_MISMATCH": ("The clip shows exactly the planned moment: only the people named in it, in the named place, "
                      "each doing their own planned action with the named objects, nobody added, missing or swapped "
                      "into another person's role."),
    "FACE_DRIFT": ("Each person keeps exactly the face of their identity reference image from the first frame to the "
                   "last: the same face shape, eyes, nose, hairline and age, with no drift toward another face."),
    "COSTUME_IDENTITY": ("Each person wears exactly the costume colours and garments of their identity reference "
                         "image for the whole clip; no garment changes colour or style."),
    "HAND_ARTIFACT": ("Every hand has a natural shape with five separate fingers from the first frame to the last; "
                      "fingers never merge, bend wrongly or pass through objects."),
    "VOICE_GENDER_MISMATCH": ("Every line is spoken in the speaker's own voice from their audio reference: a woman "
                              "speaks with a woman's voice and a man with a man's voice; nobody borrows another "
                              "person's voice."),
    "CAMERA_WOBBLE": ("The camera never shakes, sways or warps: the background and the edges of the frame stay "
                      "solid and still unless the camera makes its one declared move, and no nod, gesture or step "
                      "of a person ever moves the frame."),
    "SKIN_SHEEN": ("Every face keeps natural matte skin and dry hair from the first frame to the last: real skin "
                   "texture with fine pores and a slightly uneven tone under soft, diffused light, no beauty smoothing or "
                   "retouching, no specular highlights anywhere on the face, no oily, glossy, waxy or plastic sheen, "
                   "no harsh over-sharpened detail, and a soft fine film grain over the whole picture."),
    "EXTRA_SPEECH": ("Only the dialogue is heard, every sentence of it complete and in order; every other sentence "
                     "here is silent stage direction that nobody reads aloud, and nothing else is said."),
    "SILENT_MOUTH": ("Only a person whose line is heard moves the lips, and only while that line is heard; everyone "
                     "else keeps the lips closed and still from the first frame to the last, with no talking, "
                     "murmuring or mouthing of words."),
}
#: burned-text redo retry n (escalation, 2026-11-20 E18: three of four redone units burned the same line again):
#: each retry words the clean-picture sentence differently, so the prompt (and the request) differs from every take
#: before it; never the S6 retry sentences (h3_burn_retry.RETRY_SENTENCES) or SENTENCES["BURNED_TEXT"]
BURN_RETRY_SENTENCES = {
    1: ("The image carries no writing of any sort: the spoken line lives only in the soundtrack, and the lower "
        "half of every frame shows only clothing, hands and the set."),
    2: ("Treat the frame as a clean film negative with no titles: no letter, character, caption bar or written "
        "word is ever drawn over the scene, from the first frame to the last."),
    # the burn escalation (v7): the take after the retries, opening on a freshly re-rendered clean first frame
    3: ("The picture is a clean photographed scene with no overlay: words are only spoken aloud, and the lower part "
        "of the frame always shows the people, their clothes and the set, never any lettering."),
}
#: PROP_TEXT_NOT_CAPTION_DRIFT_V1 (El hombre de España E01 VU-003, 2026-12-15): the caption-only burn sentences for a
#: unit whose prop is meant to carry writing (a note's handwriting, a letterhead) -- never "nothing is written
#: anywhere"; retry n words it differently like BURN_RETRY_SENTENCES
PROP_WRITING_BURN_SENTENCES = {
    0: ("No captions, subtitles or logos appear over the picture, and the spoken words are only heard; the only "
        "writing in the picture is the writing on the {prop} itself."),
    1: ("The spoken line lives only in the soundtrack: no caption or subtitle is drawn over the scene, and the lower "
        "half of every frame shows only clothing, hands and the set; only the {prop} carries its own writing."),
    2: ("Treat the frame as a clean film negative with no titles: no caption bar or subtitle is ever drawn over the "
        "scene from the first frame to the last; the writing on the {prop} stays on the {prop}."),
    3: ("The picture is a clean photographed scene with no overlay: words are only spoken aloud and never appear as "
        "captions; the only lettering anywhere is the writing on the {prop}."),
}
#: retries of a fix-round burned-text redo (detection-triggered, inside NALU_FINAL_FIX_BUDGET_CREDITS)
FIX_BURN_RETRY_MAX = 2
FIX_BURN_RETRY_ENV = "NALU_FINAL_FIX_BURN_RETRY_MAX"
#: burn escalation (v7, 2026-11-27): ONE more take of a unit still burned after the fix-round redo and its retries,
#: with changed INPUTS -- @Image1 is a fresh gpt-image-2 Img2Img re-render of the unit's start frame (never footage
#: of a burned take, never an H3 tail) -- inside its own per-episode cap (video take + clean frame)
BURN_ESCALATION_RETRY = FIX_BURN_RETRY_MAX + 1
BURN_ESCALATION_ENV = "NALU_FINAL_FIX_BURN_ESCALATION_CREDITS"
DEFAULT_BURN_ESCALATION_CREDITS = 15
#: the Img2Img prompt of the clean first frame (no text in it; same people, place, pose, framing and light)
CLEAN_FRAME_PROMPT = ("Re-render this exact frame as a fresh, clean film still: the same people with the same faces, "
                      "hair, age, costumes and colours, the same poses, positions and expressions, the same place, "
                      "set dressing, camera position, framing and light. Nothing is written anywhere in the image: no "
                      "subtitles, captions, letters, characters, words, signs with lettering, logos or watermarks, "
                      "and the lower part of the frame shows only the people, their clothes and the set. Keep the "
                      "image's own visual style; add no new person or object.")
_ASCII_TEXT = re.compile(r"^[A-Za-z][A-Za-z ,'\-]{0,60}$")


# ------------------------------------------------------------------------------------------------- settings
def budget_credits(env: dict[str, str] | None = None) -> int:
    raw = str((os.environ if env is None else env).get(BUDGET_ENV, DEFAULT_BUDGET)).strip()
    try:
        return max(0, int(float(raw)))
    except ValueError:
        return DEFAULT_BUDGET


def owner_redo_budget(env: dict[str, str] | None = None) -> int:
    """``NALU_FINAL_FIX_OWNER_REDO_CREDITS`` (default 60; 0 = owner redos share the round's budget only)."""
    raw = str((os.environ if env is None else env).get(OWNER_BUDGET_ENV, DEFAULT_OWNER_BUDGET)).strip()
    try:
        return max(0, int(float(raw)))
    except ValueError:
        return DEFAULT_OWNER_BUDGET


def rounds(env: dict[str, str] | None = None) -> int:
    """Fix rounds allowed per episode: 0 (disabled) or 1.  Never more: the second verdict always proceeds."""
    raw = str((os.environ if env is None else env).get(ROUNDS_ENV, DEFAULT_ROUNDS)).strip()
    try:
        return 1 if int(float(raw)) >= 1 else 0
    except ValueError:
        return DEFAULT_ROUNDS


def fix_class(kind: str) -> str:
    return FREE if kind in FREE_KINDS else PAID if kind in PAID_KINDS else RECORD


def classify_text(text: str) -> str:
    low = str(text or "").lower()
    for kind, words in KEYWORDS:
        if any(w in low for w in words):
            return kind
    return "OTHER"


# ------------------------------------------------------------------ strong wording (any path, any item)
#: model-burned on-screen text, whatever the path / item says (E18 2026-11-20: a reviewer problem "model-burned
#: '劳烦师兄了' at 32.75 s" fell through to OTHER / record-only).  Our own subtitles are never "burned" and never
#: "in the picture" in these words, so the patterns stay specific to text the model drew into the frame.
_BURN_PATTERNS = tuple(re.compile(p, re.IGNORECASE) for p in (
    r"burn(?:ed|t)-in\b", r"burn(?:ed|t)\s+(?:in(?:to)?|onto)\s+(?:the\s+)?(?:picture|frame|image|video|clip|shot)\b",
    r"model[- ]?(?:burn(?:ed|t)?|drawn|rendered|generated)\b.{0,24}(?:text|caption|subtitle|line|letter|word|glyph|字|[\"'“「『])",
    r"burn(?:ed|t)\s+(?:in(?:to)?\s+)?(?:the\s+)?(?:text|caption|subtitle|line|lettering|words?|glyphs?|dialogue)",
    r"(?:text|caption|subtitle|lettering|words?|glyphs?)\s+(?:is |are |was |were |gets? |got )?burn(?:ed|t)\b",
    r"(?:lettering|text|writing|words)\b.{0,30}\b(?:in|into|on) (?:the |its )?(?:picture|frame|image)\b",
    r"(?:quoted|spoken|dialogue) line\b.{0,30}\b(?:rendered|written|drawn|shown|appears?) (?:on[- ]?screen|in (?:the )?(?:picture|frame))",
    r"(?:rendered|written|drawn|printed|painted) (?:on[- ]?screen|in(?:to)? (?:the )?(?:picture|frame|image))",
    r"on[- ]?screen (?:text|lettering|words?|glyphs?)", r"(?:stray|extra|second|duplicate|garbled|model) (?:caption|subtitle|text)",
    r"text overlay",
    r"烧(?:字|进|入|录|在|上|到|出|着)", r"字幕上叠", r"叠(?:了|着)?(?:一行|一串)?(?:字(?!幕)|文字|台词)",
    r"画面(?:里|中|上|内)(?:的|出现|有|浮现|多出|多了|显示)?(?:了|一行|一串|几个)?(?:字(?!幕)|文字|台词|字样)",
    r"屏幕(?:里|中|上)(?:的|出现|有|浮现|显示)?(?:了|一行)?(?:字(?!幕)|文字|台词)",
    r"(?:出现|浮现|多出|多了)(?:了)?(?:一行|一串|几个)?(?:文字|字样)", r"(?:多余|额外|模型|第二(?:行|条)?)(?:生成)?(?:的)?字幕",
    r"(?:台词|对白)[^。；;]{0,14}(?:显示|出现|写|印)在(?:画面|屏幕)",
))
#: burned-text keywords of KEYWORDS strong enough to override an item ("多出一个" also means an extra person)
_BURN_STRONG_WORDS = tuple(w for w in dict(KEYWORDS)["BURNED_TEXT"]
                           if w not in ("乱码",))
#: our own subtitles are "captions" too: on a subtitle item the burned override needs an explicit model / extra mark
_SUBTITLE_ITEMS = ("QA-SUBTITLE-WRAP", "CRAFT-SUBTITLE-READABILITY")
_MODEL_MARK = re.compile(r"model|模型|stray|extra|second|duplicate|多余|额外|第二|重影|烧", re.IGNORECASE)
#: identity / face drift wording beyond KEYWORDS (also when the item names a record-only class)
_FACE_PATTERNS = tuple(re.compile(p, re.IGNORECASE) for p in (
    r"face (?:drift|chang|morph|shift|swap)", r"(?:different|another|wrong) (?:face|person|actor|actress)",
    r"identity (?:drift|swap|change|mismatch)", r"(?:facial )?features (?:change|shift|morph)",
    r"(?:morph|transform|turn)s? into (?:another|a different|someone)", r"no longer looks like",
    r"脸(?:变|型变|不一样|不像|换)", r"(?:相貌|面容|长相|五官)(?:变|不一致|不一样)", r"换(?:了)?(?:一个人|个人|脸)",
    r"(?:变成|成了)(?:了)?(?:另一个|别人|另一人)", r"不像(?:同一个人|本人)", r"身份(?:漂移|错乱|互换)",
))
#: skin sheen wording beyond KEYWORDS
_SHEEN_PATTERNS = tuple(re.compile(p, re.IGNORECASE) for p in (
    r"(?:oily|greasy|glossy|shiny|waxy|plastic|sweaty|wet)[- ](?:looking )?(?:skin|face|forehead|complexion|sheen)",
    r"skin (?:sheen|shine|looks (?:oily|greasy|wet|plastic|waxy))", r"(?:wet|damp)[- ](?:looking )?hair",
    r"油(?:光|亮|腻)", r"(?:皮肤|脸上|额头)(?:发亮|反光|油)", r"满脸(?:油|汗)", r"汗津津", r"(?:头发|发丝)(?:湿|潮)",
    # v10 (焚骨宴 E03): plastic / waxy / over-sharpened faces are the owner's 「油腻」 class too
    r"(?:plastic|waxy|wax-like|over-?sharpened|over-?smoothed)[- ](?:looking )?(?:skin|faces?|complexion|texture)",
    r"(?:skin|faces?)\b.{0,24}\b(?:plastic|waxy|over-?sharpened)", r"beauty[- ]filter(?:ed)?",
    r"(?:面部|脸部|脸上|脸|皮肤|肤质|肤色|肤纹|额头|额|鼻梁|鼻|颊)[^。；;，,]{0,12}(?:塑料|蜡质|蜡感|蜡亮|蜡像|过度锐化|过锐|"
    r"油亮|亮油|发亮|亮斑|高光过|反光过强|磨皮)",
    r"塑料(?:感|质感|脸|皮)", r"蜡(?:质|感|亮|像)(?:的)?(?:脸|皮|肤|质感)?", r"抹(?:了)?(?:亮)?油", r"磨皮(?:感|过度)?",
))
#: lips moving with no sound (KO E01 0:39, 2026-11-24) -- whatever the item says (QA-LIPSYNC is record-only)
_SILENT_MOUTH_PATTERNS = tuple(re.compile(p, re.IGNORECASE) for p in (
    r"(?:mouth|lips?)\W+(?:\w+\W+){0,3}(?:mov\w*|open\w*|talk\w*|speak\w*)\W+(?:\w+\W+){0,4}(?:no|without|but no|with no)\W+"
    r"(?:\w+\W+){0,2}(?:sound|audio|voice|dialogue)",
    r"(?:talk|speak)\w*\W+(?:\w+\W+){0,3}(?:silently|in silence|with no sound|without sound)",
    r"嘴.{0,6}(?:动|张合|一张一合|开合).{0,10}(?:没|无|听不到)(?:有)?(?:声|音|台词)",
    r"(?:无声|没有声音|没声音).{0,6}(?:说话|张嘴|动嘴|嘴动|对口型)",
))
#: the set / whole frame moving with the actor (KO E05 2026-11-21) beyond KEYWORDS -- whatever the item says
_WOBBLE_PATTERNS = tuple(re.compile(p, re.IGNORECASE) for p in (
    r"(?:background|set|frame|picture|whole (?:frame|image))\b.{0,30}\b(?:moves?|moving|shifts?|sways?|shakes?|"
    r"wobbles?|jitters?|drifts?)\b.{0,20}\b(?:with|along with|together with)\b",
    r"(?:camera|frame) (?:shake|wobble|jitter|sway)", r"jello|rubber[- ]?sheet|whole[- ]frame warp",
    r"(?:背景|画面|整个画面|镜头)[^。；;]{0,8}(?:跟着|随着|一起)[^。；;]{0,6}(?:动|晃|抖|移|摇)",
    r"(?:镜头|画面)(?:在)?(?:晃|抖|摇晃|抖动)", r"果冻(?:效应|感)?",
))
#: a character reference / model sheet drawn AS the picture (JA-01 E04 VU-007 2026-11-21: H3 copied the multi-view
#: identity sheet -- bust, big face close-up, front / side / back full bodies -- over the background; reviewed as
#: CRAFT-SHOT-GRAMMAR "对白中突兀切入角色设定三视图静态立绘" and "重复人物叠影和设定卡式静态构图")
_SHEET_PATTERNS = tuple(re.compile(p, re.IGNORECASE) for p in (
    r"(?:character|reference|model|design|setting|concept|turnaround)[- ]?(?:sheet|board)", r"setting card",
    r"turn-?around", r"three[- ]view", r"multi[- ]?view", r"(?:front|side|back)[ ,/]+(?:and |/ )?(?:side|back)[ ,/]+"
    r"(?:and |/ )?(?:back|front)\s+(?:view|full[- ]body)", r"(?:orthographic|reference) views?",
    r"(?:duplicat|repeat|multiple|several|extra|two|three|four)\w*\s+(?:copies|copy|instances?|clones?)\s+of\s+(?:the\s+)?"
    r"(?:same\s+)?(?:character|person|actor|actress|him|her)",
    r"(?:same|one) (?:character|person) (?:appears|shown|drawn) (?:twice|several times|multiple times|three times)",
    r"close-?up inset", r"(?:face|portrait) inset",
    r"设定(?:图|卡|稿|画|表)", r"三视图", r"多视图", r"转面图", r"立绘", r"人设(?:图|卡)", r"角色卡", r"定妆照",
    r"(?:重复|多个|两个|几个)(?:的)?(?:同一)?(?:个)?(?:人物|角色|人)(?:叠影|重影|分身|副本)", r"人物(?:叠影|分身)",
    r"同一(?:个)?(?:人物|角色|人)(?:出现|画了)?(?:两次|多次|三次)",
))
#: two stacked identical / near-identical subtitle lines = the model's burned line under our caption (JA-01 E04 VU-004:
#: Gemini QA-SUBTITLE-WRAP "字幕行重复叠加显示", reviewer "同一句字幕在底部重复叠加")
_STACKED_SUBTITLE_PATTERNS = tuple(re.compile(p, re.IGNORECASE) for p in (
    r"(?:stacked|doubled|duplicated?|repeated|ghost(?:ed)?|double)\s+(?:subtitle|caption)s?",
    r"(?:subtitle|caption)s?\s+(?:line\s+)?(?:is |are )?(?:stacked|doubled|duplicated|repeated|shown twice|appears? twice)",
    r"two\s+(?:identical|near[- ]identical|matching|same)\s+(?:subtitle\s+|caption\s+)?lines",
    r"same\s+(?:subtitle|caption|line)\s+(?:appears|shown|displayed)\s+twice",
    r"字幕(?:行)?[^。；;]{0,6}(?:重复|叠加|重叠|叠在一起|出现两次|两遍|双行)", r"(?:重复|双重|两行相同|两行一样)(?:的)?字幕",
    r"同一(?:句|行|条)(?:台词|字幕)[^。；;]{0,10}(?:重复|叠|两次|两遍)", r"字幕重影", r"重复叠加",
    r"两行(?:几乎)?(?:相同|一样|一模一样)",
))


#: "differs from the design sheet" compares a character WITH its card -- not a sheet in the picture ...
_SHEET_COMPARE = re.compile(r"不符|不一致|不像|不对|偏离|对照|对比|相比|跟.{0,8}不|和.{0,8}不(?:同|一样)|与.{0,8}不(?:同|一样)|"
                            r"\bmatch|differ|mismatch|deviat|compar|consisten|on-model|off-model", re.IGNORECASE)
#: ... unless the wording also says the sheet is what is shown
_SHEET_SHOWN = re.compile(r"切入|插入|出现|画面(?:是|变成|里是|中是|成了)|式|静态|叠影|分身|\bcopied|\bcuts? to|\binsert|"
                          r"appears?\b|\bshown\b|drawn as|as the (?:picture|frame|shot)|in the (?:picture|frame|shot)|"
                          r"\bstatic\b|\bagain\b", re.IGNORECASE)


def sheet_leak_text(text: str) -> bool:
    """The wording describes a character reference / model sheet (or duplicated copies of a character) IN the
    picture.  A comparison with the character's card ("hair differs from the design sheet") is not one, unless the
    wording also says the sheet is what is shown."""
    text = str(text or "")
    if not _matches(_SHEET_PATTERNS, text):
        return False
    return not _SHEET_COMPARE.search(text) or bool(_SHEET_SHOWN.search(text))


def stacked_subtitle_text(text: str) -> bool:
    """The wording describes two stacked identical / near-identical subtitle lines (model-burned line under ours)."""
    return _matches(_STACKED_SUBTITLE_PATTERNS, str(text or ""))


#: speaker / voice gender mismatch (E18 2026-11-20 P1: "a woman on screen is given a low male voice line")
_VOICE_GENDER_PATTERNS = tuple(re.compile(p, re.IGNORECASE) for p in (
    r"(?:woman|girl|female|lady|she)\b.{0,40}\b(?:male|man's|men's|masculine|deep|low) voice",
    r"(?:man|boy|male|he)\b.{0,40}\b(?:female|woman's|feminine|girl's|high-pitched) voice",
    r"(?:male|female|masculine|feminine) voice\b.{0,40}\b(?:woman|girl|man|boy|female|male)\b",
    r"voice (?:gender|sex) (?:mismatch|wrong)", r"(?:gender|sex)[- ](?:mismatch|wrong)\b.{0,20}voice",
    r"(?:女|女性|女子|女人|姑娘|女孩|她)[^。；;]{0,16}(?:男声|男性声|男人的声|男子的声|低沉的男)",
    r"(?:男|男性|男子|男人|他)[^。；;]{0,16}(?:女声|女性声|女人的声|女子的声)",
    r"(?:男声|女声)[^。；;]{0,10}(?:配给|配在|给了|安在)", r"声音(?:与|和)?(?:角色)?性别不符", r"性别(?:不符|错)",
))


def _matches(patterns: tuple[re.Pattern[str], ...], text: str) -> bool:
    return any(p.search(text) for p in patterns)


def strong_kind(text: str) -> str | None:
    """The kind a finding's wording names beyond doubt (burned text first, then voice gender, identity / face drift
    and skin sheen), or None.  Used whatever the path or item, so a reviewer-problem / Gemini OTHER finding that
    describes model-burned text is never record-only."""
    text = str(text or "")
    low = text.lower()
    if sheet_leak_text(text):
        return "REFERENCE_SHEET_LEAK"
    if stacked_subtitle_text(text):
        return "BURNED_TEXT"
    if _matches(_BURN_PATTERNS, text) or any(w in low for w in _BURN_STRONG_WORDS):
        return "BURNED_TEXT"
    if _matches(_VOICE_GENDER_PATTERNS, text):
        return "VOICE_GENDER_MISMATCH"
    if _matches(_SILENT_MOUTH_PATTERNS, text):
        return "SILENT_MOUTH"
    if _matches(_FACE_PATTERNS, text):
        return "FACE_DRIFT"
    if _matches(_SHEEN_PATTERNS, text):
        return "SKIN_SHEEN"
    if _matches(_WOBBLE_PATTERNS, text):
        return "CAMERA_WOBBLE"
    return None


def classify(item: str | None, text: str = "") -> str:
    """Fix kind of one finding.  Wording that names model-burned text wins over any item; otherwise the QA item
    decides when it names an actionable kind, and a record-only / unknown item yields to wording that names voice
    gender, face drift / identity swap or skin sheen."""
    item = str(item or "").upper()
    strong = strong_kind(text)
    if strong == "REFERENCE_SHEET_LEAK":
        return strong  # the picture IS the identity sheet: whatever the class label says (E04 VU-007)
    if strong == "BURNED_TEXT" and stacked_subtitle_text(text):
        return strong  # two stacked identical lines = the model's line under ours, even under QA-SUBTITLE-WRAP
    if strong == "BURNED_TEXT" and (item not in _SUBTITLE_ITEMS or _MODEL_MARK.search(str(text or ""))):
        return "BURNED_TEXT"
    if strong == "BURNED_TEXT":
        strong = None
    if item == "QA-LOOKALIKE-CAST" and (strong == "FACE_DRIFT" or classify_text(text) == "FACE_DRIFT"):
        return "FACE_DRIFT"  # an in-shot identity swap reported under the look-alike item is a redo, not a record
    if item in ITEM_KIND:
        kind = ITEM_KIND[item]
        if fix_class(kind) == RECORD and strong:
            return strong
        return kind
    if item == "LOOK-DRIFT":
        kind = strong or classify_text(text)
        return kind if kind in ("FACE_DRIFT", "BURNED_TEXT", "SKIN_SHEEN") else "COSTUME_IDENTITY"
    if strong:
        return strong
    return classify_text(text)


# ------------------------------------------------------------------------------------------------- findings
def _num(value: Any) -> float | None:
    try:
        return None if value is None or isinstance(value, bool) else float(value)
    except (TypeError, ValueError):
        return None


def _span(row: dict[str, Any]) -> tuple[float, float] | None:
    at = _num(row.get("at_seconds"))
    if at is not None:
        return at, at
    window = row.get("window")
    if isinstance(window, (list, tuple)) and len(window) == 2 and _num(window[0]) is not None:
        end = _num(window[1])
        return float(window[0]), float(end if end is not None else window[0])
    start = _num(row.get("start"))
    if start is not None:
        end = _num(row.get("end"))
        return start, end if end is not None else start
    return None


def _kb_scope(row: dict[str, Any]) -> dict[str, Any]:
    """The reviewer's optional knowledge-base scope of a finding (``kb_scope`` global|language + reason): carried
    to the knowledge event, never used by the fix round."""
    scope = str(row.get("kb_scope") or "").strip().lower()
    if scope not in ("global", "language"):
        return {}
    reason = str(row.get("kb_scope_reason") or "").strip()[:200]
    return {"kb_scope": scope, **({"kb_scope_reason": reason} if reason else {})}


#: VIEWER_NOTICE_V1 (line owner 2026-12-16: gpt-6.3-astra reviews every cut and names 30-60 problems): of a one-call
#: review only a P0 / P1 fault a viewer notices at first sight earns a paid redo; the rest is recorded.  Severity still
#: ranks what the caps cover.  Burned text and skin sheen keep their own owner rules.  An older review carries no
#: ``viewer_notice`` and is planned exactly as before.
NOTICED, NOT_NOTICED = "clear", "NOT_CLEARLY_NOTICED"
NOTICE_EXEMPT = ("BURNED_TEXT", "SKIN_SHEEN")
NOTICE_MATCH_S = 2.0


def noticed(problem: dict[str, Any]) -> str:
    clear = str(problem.get("viewer_notice") or "").strip().lower() == NOTICED
    return NOTICED if clear and severity_of(problem.get("severity")) in ("P0", "P1") else "slight"


def checklist_notice(out: list[dict[str, Any]]) -> None:
    """The must-check rows of a one-call review repeat its problems without a severity: each takes the notice of the
    problem it repeats (same kind, same moment), ``slight`` when there is none."""
    problems = [f for f in out if f["source"] == "REVIEW_PROBLEM" and f.get("viewer_notice")]
    if not problems:
        return
    for f in out:
        if f["source"] != "QA_CHECKLIST_REVIEWER":
            continue
        kind = classify(f.get("item"), f.get("text") or "")
        match = next((p for p in problems if p["viewer_notice"] == NOTICED and p.get("kind_hint") == kind
                      and _near(f.get("window"), p.get("window"), NOTICE_MATCH_S)), None)
        f["viewer_notice"] = NOTICED if match else "slight"
        if match:
            f["severity"] = match.get("severity")


def collect_findings(report: dict[str, Any] | None, checklist: dict[str, Any] | None) -> list[dict[str, Any]]:
    """Confirmed findings of one final review: reviewer DEFECTs of the must-check list, Gemini findings the reviewer
    CONFIRMED (not within GEMINI_MATCH_S of a reviewer finding of the same item), the score report's problems and an
    identity-colour hard fail.  Measured-but-unreviewed flags and dismissed / unverified Gemini findings are not
    confirmed and are left out."""
    report = report if isinstance(report, dict) else {}
    checklist = checklist if isinstance(checklist, dict) else {}
    out: list[dict[str, Any]] = []
    for iid, row in (checklist.get("items") or {}).items():
        if (row or {}).get("status") != "DEFECT":
            continue
        for f in row.get("reviewer_findings") or [{}]:
            span = _span(f)
            out.append({"source": "QA_CHECKLIST_REVIEWER", "item": iid, "text": str(f.get("note") or ""),
                        **({"window": [round(span[0], 3), round(span[1], 3)]} if span else {})})
    reviewer = [(f["item"], f.get("window")) for f in out]
    for g in (checklist.get("video_review") or {}).get("findings") or []:
        if g.get("status") != "CONFIRMED":
            continue
        span = _span(g)
        if span and any(item == g.get("item") and w and w[0] - GEMINI_MATCH_S <= span[1]
                        and span[0] <= w[1] + GEMINI_MATCH_S for item, w in reviewer):
            continue
        note = str(g.get("note") or "")
        evidence = str(g.get("evidence") or "")
        out.append({"source": "GEMINI_CONFIRMED", "item": str(g.get("item") or "OTHER"),
                    # the evidence is classified with the note (E04: "two identical lines" under QA-SUBTITLE-WRAP)
                    "text": note + (f" | {evidence}" if evidence and evidence not in note else ""),
                    "severity": g.get("severity"),
                    **({"window": [round(span[0], 3), round(span[1], 3)]} if span else {}), **_kb_scope(g),
                    **({"scope_hint": g["scope_hint"]} if g.get("scope_hint") in ("global", "language") else {}),
                    # owner 2026-11-30 (rule B): the reviewer's PROP_TEXT / CAPTION / OVERLAY class travels along
                    **({"text_class": g["text_class"]} if g.get("text_class") in TEXT_CLASSES else {}),
                    **({"pass": g["pass"]} if g.get("pass") else {})})
    for p in report.get("problems") or []:
        if not isinstance(p, dict):
            continue
        span = _span(p)
        # a one-call review (final_direct_review.py) names the QA item itself: 30-60 free-text problems would
        # otherwise be routed by keyword (E14 2026-12-16: prop faults read as EXTRA_SPEECH on 6 of 9 units)
        named = str(p.get("qa_item") or "").upper()
        out.append({"source": "REVIEW_PROBLEM", "item": named or None, "severity": p.get("severity"),
                    **({"kind_hint": ITEM_KIND.get(named, "OTHER"),
                        "viewer_notice": noticed(p)} if named else {}),
                    "text": f"{p.get('issue') or ''} | {p.get('fix') or ''}".strip(" |"),
                    **({"window": [round(span[0], 3), round(span[1], 3)]} if span else {}), **_kb_scope(p)})
    checklist_notice(out)
    if "identity_color_mismatch" in (report.get("hard_fail") or []):
        out.append({"source": "REVIEW_HARD_FAIL", "item": None, "text": "identity colour mismatch (hard fail)",
                    "kind_hint": "COSTUME_IDENTITY"})
    out.extend(s6_unresolved_findings(checklist.get("s6_burn_unresolved")))
    out.extend(stacked_subtitle_findings(checklist.get("stacked_subtitles")))
    out.extend(edit_measure_findings(checklist.get("s7_edit_measure")))
    out.extend(s6_unresolved_findings(checklist.get("s6_wobble_unresolved")))
    out.extend(plan_parity_findings(checklist.get("plan_parity")))
    out.extend(extra_speech_findings(checklist.get("extra_speech")))
    out.extend(processing_artifact_findings(checklist.get("processing_artifacts")))
    out.extend(sheen_measured_findings(checklist))
    out.extend(q2_oily_owed_findings(checklist.get("s6_q2_oily_owed")))
    return out


S6_SOURCE = "S6_UNRESOLVED"
SHEEN_SOURCE = "S6_SHEEN_MEASURE"
EDIT_SOURCE = "S7_EDIT_MEASURE"
STACKED_SOURCE = "S7_STACKED_SUBTITLE"
PLAN_SOURCE = "GEMINI_PLAN_PARITY"
SPEECH_SOURCE = "S7_ASR_SPEECH_PRECISION"
PROCESSING_SOURCE = "S7_PROCESSING_MEASURE"
#: an S6 Q2 reviewer saw 「油腻」 (skin_finish_natural FAIL) on a unit whose one S6 redo was already spent (焚骨宴 E06
#: VU-010 on device ...0301, 2026-12-07): the redo is owed to the final fix round (owner reserve), never accepted
Q2_OILY_SOURCE = "S6_Q2_OILY_OWED"
#: a planned unit with no window in the release timeline: recorded (a redo cannot put it back into the cut)
PLAN_NOT_IN_CUT = "PLAN_UNIT_NOT_IN_CUT"


def extra_speech_findings(rows: Any) -> list[dict[str, Any]]:
    """The final-cut ASR against the planned lines (nalu_qa_defect_checklist.measure_extra_speech, kept as
    ``extra_speech``; 1205 E17 2026-11-29): unscripted words spoken in a unit (H3 read the prompt's prose aloud) or a
    planned sentence missing -> EXTRA_SPEECH P1 of that unit, a trigger of the round (measured, not opinion): one
    paid redo through the round's budget.  Never a release-hold class (owner: hold only runtime short and unresolved
    burned text)."""
    out = []
    for row in rows if isinstance(rows, list) else []:
        if not isinstance(row, dict) or not row.get("unit_id"):
            continue
        what = (f"unscripted words {', '.join(map(str, (row.get('extra') or [])[:8]))}"
                if row.get("verdict") == "EXTRA_SPEECH" else
                f"missing sentence {' / '.join(map(str, (row.get('missing_sentences') or [])[:2]))}")
        w = row.get("window")
        out.append({"source": SPEECH_SOURCE, "item": "QA-EXTRA-SPEECH", "kind_hint": "EXTRA_SPEECH",
                    "severity": "P1", "trigger": True, "unit_id": str(row["unit_id"]),
                    **({"window": [round(float(w[0]), 3), round(float(w[1]), 3)]}
                       if isinstance(w, (list, tuple)) and len(w) == 2 and _num(w[0]) is not None
                       and _num(w[1]) is not None else {}),
                    "text": f"S7 measured (final-cut ASR vs the planned line): {what}"})
    return out


def processing_artifact_findings(rows: Any) -> list[dict[str, Any]]:
    """The must-check list's ``processing_artifacts`` (processing_artifact_check.rows; owner rule 2026-12-04: a
    visibly 「油腻」 unit or drifting subtitles is REDONE, never released as is): OILY units and SUBTITLE_DRIFT on a
    unit our per-clip processing re-rendered -> PROCESSING_ARTIFACT (free re-render of that unit without it); drift
    on a unit nobody processed -> BURNED_TEXT (the model's own caption moves: the paid redo).  P1 and a trigger."""
    out = []
    for row in rows if isinstance(rows, list) else []:
        if not isinstance(row, dict) or row.get("kind") not in ("OILY", "SUBTITLE_DRIFT"):
            continue
        w = row.get("window")
        window = ({"window": [round(float(w[0]), 3), round(float(w[1]), 3)]}
                  if isinstance(w, (list, tuple)) and len(w) == 2 and _num(w[0]) is not None
                  and _num(w[1]) is not None else {})
        unit = {"unit_id": str(row["unit_id"])} if row.get("unit_id") else {}
        if row["kind"] == "OILY":
            text = (f"S7 measured: the unit lost fine detail against its raw video-model clip ({row.get('relative')} "
                    f"of the untouched units) -- smeared / 油腻 by per-clip processing")
        else:
            text = (f"S7 measured: on-screen text 「{row.get('text') or ''}」 drifts {row.get('drift_px')} px while "
                    "shown" + (" (per-clip processing moved the model's burned caption)" if row.get("derived")
                               else " (model-burned caption moving in its own take)"))
        kind = "PROCESSING_ARTIFACT" if row.get("derived") is not False else "BURNED_TEXT"
        prop = row.get("prop_text") if row["kind"] == "SUBTITLE_DRIFT" else None
        if prop:
            # PROP_TEXT_NOT_CAPTION_DRIFT_V1 (El hombre de España E01 VU-003 42-43 s, 2026-12-15: the handwriting
            # 「Ri315」 on a held note moved 22 px with the hand -> DRIFTING_TEXT -> HELD BURN_UNRESOLVED): a prop's
            # writing moves with the prop; owner 2026-11-30: prop text releases -- a recorded note, never a redo
            out.append({"source": PROCESSING_SOURCE, "item": "QA-BURNED-TEXT", "kind_hint": "BURNED_TEXT",
                        "severity": "P3", "trigger": False, "processing_kind": row["kind"], **unit, **window,
                        "prop_text": prop, "text_class": PROP_TEXT,
                        **({OUTSIDE_BAND_TEXT.lower(): True} if prop == "OUTSIDE_SUBTITLE_BAND" else {}),
                        "text": (f"S7 measured: on-screen text 「{row.get('text') or ''}」 moves {row.get('drift_px')} px "
                                 f"while shown -- writing on a prop ({prop}), not a caption")})
            continue
        out.append({"source": PROCESSING_SOURCE, "item": "QA-PROCESSING-ARTIFACT" if kind == "PROCESSING_ARTIFACT"
                    else "QA-BURNED-TEXT", "kind_hint": kind, "severity": "P1", "trigger": True,
                    "processing_kind": row["kind"], **unit, **window, "text": text})
    return out


def sheen_measured_findings(checklist: Any) -> list[dict[str, Any]]:
    """The free S6 skin-sheen measurement of the kept takes (the must-check list's QA-SKIN-SHEEN-DRIFT
    ``measured_flags`` with source S6_SKIN_SHEEN: SPECULAR_SHEEN / OVER_SHARPENED of the face region against the image
    the unit opened on) as SKIN_SHEEN findings of their units (v10; 焚骨宴 E03: the detector flagged VU-003/004/008/
    009/010/011, the first review confirmed only two of them, the second review all six).  P2 on its own; since
    OILY_BAR_V1 (owner rule B 2026-12-11) it only corroborates a picture judgement of the SAME unit
    (:func:`oily_clearly_bad`) -- alone it is a mild 油腻, accepted under the default terms."""
    item = (((checklist or {}).get("items") or {}).get("QA-SKIN-SHEEN-DRIFT") or {}) if isinstance(checklist, dict) \
        else {}
    out, seen = [], set()
    for flag in item.get("measured_flags") or []:
        if not isinstance(flag, dict) or flag.get("source") != "S6_SKIN_SHEEN" or not flag.get("unit_id"):
            continue
        uid = str(flag["unit_id"])
        if uid in seen:
            continue
        seen.add(uid)
        out.append({"source": SHEEN_SOURCE, "item": "QA-SKIN-SHEEN-DRIFT", "kind_hint": "SKIN_SHEEN",
                    "severity": "P2", "unit_id": uid, "unit_level": True,
                    "text": f"S6 measured: {flag.get('detail') or uid} (face region vs the unit's start frame)"})
    return out


def q2_oily_owed_findings(rows: Any) -> list[dict[str, Any]]:
    """Units the S6 Q2 reviewer judged 「油腻」 (``skin_finish_natural`` FAIL) whose one S6 redo was already spent on
    another failure (the must-check list's ``s6_q2_oily_owed``, from the S6 wave state, only while the reviewed take is
    still the unit's clip).  S6 admits them for assembly; the owner rule (2026-12-04) owes the redo to this round:
    SKIN_SHEEN P1, a trigger, an owner redo (OILY_FACE) planned from the owner reserve -- ``OWNER_REDO_UNFUNDED`` when
    the money does not cover it (焚骨宴 E06 VU-010 on device ...0301, 2026-12-07).  Since OILY_BAR_V1 (owner rule B
    2026-12-11) only with a second signal on the unit (a final reviewer, the S6 measurement); alone it is mild and
    accepted under the default terms.  Pure."""
    out, seen = [], set()
    for row in rows if isinstance(rows, list) else []:
        if not isinstance(row, dict) or not row.get("unit_id") or str(row["unit_id"]) in seen:
            continue
        seen.add(str(row["unit_id"]))
        out.append({"source": Q2_OILY_SOURCE, "item": "QA-SKIN-SHEEN-DRIFT", "kind_hint": "SKIN_SHEEN",
                    "severity": "P1", "trigger": True, "unit_id": str(row["unit_id"]), "unit_level": True,
                    "text": "S6 Q2 reviewer: oily / waxy face (skin_finish_natural FAIL); the unit's one S6 redo was "
                            f"spent ({row.get('reason') or 'ALREADY_REDONE_ONCE'}) -- the 油腻 redo is owed here"})
    return out


#: model-burned text a reviewer saw change shape while shown (owner 2026-12-04: drifting / deformed subtitles are
#: redone): deformed, garbled, flickering, ghosted, drifting
_DEFORMED_TEXT = re.compile(r"形变|变形|扭曲|乱码|错位|串位|重影|闪烁|闪出|抖动|漂移|飘|跳字|多出字|笔画|"
                            r"garbl|deform|distort|warp|morph|flicker|jitter|drift|ghost", re.IGNORECASE)
#: sources whose SKIN_SHEEN finding is a confirmed 「油腻」 (a person / Gemini looked at the picture)
_SHEEN_CONFIRMING = ("QA_CHECKLIST_REVIEWER", "GEMINI_CONFIRMED", "REVIEW_PROBLEM", "REVIEW_HARD_FAIL",
                     PROCESSING_SOURCE, Q2_OILY_SOURCE)
#: OILY_BAR_V1 (owner rule B 2026-12-11): a paid 油腻 redo needs this many independent signals on the unit, at least
#: one of them a picture judgement (:data:`_SHEEN_CONFIRMING`); the S6 measurement (SHEEN_SOURCE) only corroborates
OILY_MIN_SIGNALS = 2
OILY_MILD = "OILY_MILD_ACCEPTED"
#: v13 (owner 2026-12-14): 「油腻」 is fixed by the free S7 face de-shine, never a paid redo; NALU_OILY_PAID_REDO=1 reverts
OILY_PAID_REDO_ENV = "NALU_OILY_PAID_REDO"
OILY_DESHINE = "OILY_DESHINE_HANDLED"
DESHINE_HANDLED = "DESHINE_HANDLED"


def oily_by_deshine(env: dict[str, str] | None = None) -> bool:
    """True (default since 2026-12-14) when 「油腻」 findings are recorded and left to the free S7 face de-shine instead
    of a paid redo; ``NALU_OILY_PAID_REDO=1`` brings back the OILY_BAR_V1 paid redo of a clearly bad unit."""
    raw = str((os.environ if env is None else env).get(OILY_PAID_REDO_ENV) or "").strip().lower()
    return raw not in ("1", "true", "yes", "on")


def _sources(f: dict[str, Any]) -> set[str]:
    return {str(x) for x in (f.get("sources") or [f.get("source")]) if x}


def oily_unit_signals(mapped: Iterable[dict[str, Any]]) -> dict[str, set[str]]:
    """unit -> every source of its SKIN_SHEEN findings (two reviewers at different moments of one unit are two
    signals of that unit).  Pure."""
    out: dict[str, set[str]] = {}
    for f in mapped or []:
        if isinstance(f, dict) and f.get("kind") == "SKIN_SHEEN" and f.get("unit_id"):
            out.setdefault(str(f["unit_id"]), set()).update(_sources(f))
    return out


def oily_clearly_bad(f: dict[str, Any], unit_signals: dict[str, set[str]] | None = None) -> bool:
    """A SKIN_SHEEN finding that is CLEARLY bad (owner rule B 2026-12-11): >= OILY_MIN_SIGNALS distinct sources on
    its unit (``unit_signals``, else the finding's own) and at least one a picture judgement.  The measurement alone
    or one judgement alone is mild.  Pure."""
    sources = _sources(f) | set((unit_signals or {}).get(str(f.get("unit_id") or ""), set()))
    return len(sources) >= OILY_MIN_SIGNALS and bool(sources & set(_SHEEN_CONFIRMING))


#: owner 2026-11-30 / 2026-12-06 (焚骨宴 E05 VU-004): text outside our subtitle band (signs, plaques, set dressing,
#: props -- even garbled) is not a burn: never a paid redo, an owner redo or a release hold, only a recorded note
OUTSIDE_BAND_TEXT = "OUTSIDE_SUBTITLE_BAND"


def not_a_caption_burn(f: dict[str, Any]) -> bool:
    """A burned-text finding / suspect that is a prop's or the set's writing: measured outside our subtitle band,
    or classified PROP_TEXT by its reviewer (``text_class`` / wording).  Pure."""
    if not isinstance(f, dict):
        return False
    sus = f.get("suspect") if isinstance(f.get("suspect"), dict) else {}
    if f.get("outside_subtitle_band") or sus.get("outside_subtitle_band"):
        return True
    return reviewer_text_class(f) == PROP_TEXT


def owner_redo_reason(f: dict[str, Any], *, sheen_confirmed: bool,
                      unit_signals: dict[str, set[str]] | None = None) -> str | None:
    """Why the owner rule (2026-12-04) makes this finding a must-redo of its unit, or None.  Pure."""
    kind, source = f.get("kind"), str(f.get("source") or "")
    sources = set(f.get("sources") or [source])
    if kind == "SKIN_SHEEN":
        # OILY_BAR_V1 (owner rule B 2026-12-11): clearly bad only -- two signals, one of them a picture judgement;
        # ``sheen_confirmed`` (someone saw 油腻 elsewhere in the cut) no longer lifts a measured-only unit
        return "OILY_FACE" if oily_clearly_bad(f, unit_signals) else None
    if kind == "PROCESSING_ARTIFACT":
        return "PROCESSING_ARTIFACT"
    if kind == "BURNED_TEXT":
        text = " ".join([str(f.get("text") or ""), *map(str, f.get("merged_text") or [])])
        # PROP_TEXT_NOT_CAPTION_DRIFT_V1 (El hombre de España E01 VU-003 42-43 s, 2026-12-15): a drift run measured as
        # a prop's writing is consulted before the drift rule -- owner 2026-11-30: prop text releases
        if f.get("prop_text") and not_a_caption_burn(f):
            return None
        if f.get("processing_kind") == "SUBTITLE_DRIFT" or f.get("rerouted_from") == "PROCESSING_ARTIFACT":
            return "DRIFTING_TEXT"
        if sources & {"QA_CHECKLIST_REVIEWER", "GEMINI_CONFIRMED", "REVIEW_PROBLEM", STACKED_SOURCE} \
                and (deformed_positively(text) or stacked_subtitle_text(text)):
            return "DEFORMED_TEXT"
        # owner 2026-12-05 (焚骨宴 E03): a burn S7 measured beyond tolerance (wrong / garbled / warping text) is the
        # owner's burn redo -- planned first, from the owner reserve; still beyond after it: the release hold
        if f.get("beyond_tolerance"):
            return "WRONG_BURN"
    return None


#: caption-like wording of a reviewer's burned-text finding (subtitle / caption / garbled / deformed)
_CAPTION_WORDS = re.compile(r"字幕|台词字|caption|subtitle", re.IGNORECASE)
CROSSFADE_OF_CORRECT_BURN = "CROSSFADE_OF_CORRECT_BURN"


def accepted_burn_units(mapped: list[dict[str, Any]], extra: Iterable[str] = ()) -> set[str]:
    """Units whose burned captions S7 measured within tolerance (strict verdicts all ACCEPT_* / NO_BURN, at least one
    accepted; subtitle_text_match.BURN_TOLERANCE), from the S6 findings' ``strict_burn_verdicts`` plus ``extra``."""
    out = {str(u) for u in extra or ()}
    for f in mapped:
        verdicts = [str(v).upper() for v in f.get("strict_burn_verdicts") or []]
        if f.get("unit_id") and verdicts and not any(v.startswith("REJECT") for v in verdicts) \
                and any(v.startswith("ACCEPT") for v in verdicts):
            out.add(str(f["unit_id"]))
    return out


# ---------------------------------------------------------------- OUR_CAPTION_ROWS_V1 (焚骨宴 E08, 2026-12-10)
#: a reviewer's (opinion) burned-text finding the local OCR measured as nothing but our own caption rows
OUR_CAPTION_ONLY = "OUR_CAPTION_ONLY"
#: sources that are a reviewer's / Gemini's opinion of the picture (not a measurement of it)
OPINION_BURN_SOURCES = frozenset({"QA_CHECKLIST_REVIEWER", "GEMINI_CONFIRMED", "REVIEW_PROBLEM", "REVIEW_HARD_FAIL"})
#: our subtitle band for a measured run's centre (gemini_review_passes.SUBTITLE_BAND / h3_burn_retry.SUBTITLE_BAND)
MEASURE_BAND_Y = (0.55, 0.95)
#: slack around a finding's window when it names no unit (a reviewer's point timestamp is approximate)
MEASURE_SLACK_S = 1.0


def caption_band_measure(pack: dict[str, Any] | None, final_sha: str | None = None) -> dict[str, Any] | None:
    """The local OCR's text measurement of one cut (av_evidence_pack: every read classified against OUR cue text and
    timing from the ASS -- a read that is our caption on screen is OURS, anything else a burned run; two caption-band
    rows saying the same line a stacked run) as {burned, stacked}, or None when it cannot speak for this cut: another
    cut's pack, no frames scanned, no burned-text / stacked measurement, or no ASS captions to tell ours apart."""
    if not isinstance(pack, dict) or not pack:
        return None
    if final_sha and pack.get("media_sha256") != final_sha:
        return None
    bt, st = pack.get("burned_text"), pack.get("stacked_subtitles")
    if not isinstance(bt, dict) or not isinstance(st, dict) or "runs" not in bt or "runs" not in st:
        return None
    if not pack.get("frames_scanned") or not ((pack.get("subtitle_wrap") or {}).get("ass") or {}).get("captions"):
        return None
    return {"burned": [r for r in bt.get("runs") or [] if isinstance(r, dict)],
            "stacked": [r for r in st.get("runs") or [] if isinstance(r, dict)]}


def measured_text_class(measure: dict[str, Any] | None, window: Any) -> str:
    """What the local OCR read in ``window`` beyond our own caption rows: '' (a stacked duplicate of a line, or a
    burned run in our subtitle band -- a caption burn, or unknown), OUTSIDE_BAND_TEXT (every burned run there sits
    outside our band: a prop / sign), OUR_CAPTION_ONLY (no burned or stacked run at all: the only text there is our
    caption -- e.g. one cue wrapped onto two rows).  Pure."""
    if not measure or not isinstance(window, (list, tuple)) or len(window) != 2 or _num(window[0]) is None:
        return ""
    a = float(window[0])
    b = float(_num(window[1]) if _num(window[1]) is not None else a)

    def hits(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
        out = []
        for r in rows:
            r0, r1 = _num(r.get("start")), _num(r.get("end"))
            if r0 is not None and r0 <= b and a <= (r1 if r1 is not None else r0):
                out.append(r)
        return out
    if hits(measure.get("stacked") or []):
        return ""
    burned = hits(measure.get("burned") or [])
    if not burned:
        return OUR_CAPTION_ONLY
    ys = [_num(r.get("y_frac") if r.get("y_frac") is not None else r.get("y")) for r in burned]
    if all(y is not None and not (MEASURE_BAND_Y[0] <= y <= MEASURE_BAND_Y[1]) for y in ys):
        return OUTSIDE_BAND_TEXT
    return ""


def measure_window(f: dict[str, Any], segments: list[dict[str, Any]] | None = None) -> list[float] | None:
    """The span a burned-text finding is measured over: its unit's whole segment in the cut (the most conservative --
    any foreign run anywhere in the unit keeps the finding), else its own window +- MEASURE_SLACK_S."""
    uid = str(f.get("unit_id") or "")
    for seg in segments or []:
        if uid and str(seg.get("unit_id") or "") == uid and _num(seg.get("output_start")) is not None \
                and _num(seg.get("output_end")) is not None:
            return [float(seg["output_start"]), float(seg["output_end"])]
    span = _span(f)
    return [span[0] - MEASURE_SLACK_S, span[1] + MEASURE_SLACK_S] if span else None


def opinion_burn_class(f: dict[str, Any], measure: dict[str, Any] | None,
                       segments: list[dict[str, Any]] | None = None) -> str:
    """OUR_CAPTION_ONLY / OUTSIDE_BAND_TEXT for a BURNED_TEXT finding that only reviewers / Gemini raised (no S6, S7
    stacked or drift measurement behind it) where the local OCR measured nothing but our caption rows / only text
    outside our band; '' otherwise (the finding stands).  焚骨宴 E08 (2026-12-10): the second review called our own
    cue wrapped onto two rows (0.711H / 0.752H) a model burn 「压在我方字幕下方」 and the release was held
    BURN_UNRESOLVED on it; a ledger close-up's writing (y 0.44) held it too.  Pure."""
    if not isinstance(f, dict) or f.get("kind") != "BURNED_TEXT" or f.get("processing_kind") \
            or f.get("rerouted_from") or f.get("beyond_tolerance"):
        return ""
    sources = {str(x) for x in (f.get("sources") or [f.get("source")]) if x}
    if not sources or not sources <= OPINION_BURN_SOURCES:
        return ""
    return measured_text_class(measure, measure_window(f, segments))


def mark_owner_redo(mapped: list[dict[str, Any]], accepted_burns: Iterable[str] = (),
                    caption_measure: dict[str, Any] | None = None,
                    segments: list[dict[str, Any]] | None = None) -> list[dict[str, Any]]:
    """v10: owner-rule findings (「油腻」 faces whatever rendered them, deformed / drifting burned text) are flagged
    ``owner_redo`` with their reason, raised to P1 and made a trigger of the round.  OILY_BAR_V1 (owner rule B
    2026-12-11): a 「油腻」 unit only when CLEARLY bad (:func:`oily_clearly_bad`); a mild one is recorded and accepted
    under the default terms (``oily_mild_accepted``).  Returns the new list.  Pure.

    Owner 2026-12-05 (焚骨宴 E03): H3 burns its captions phrase by phrase with a brief cross-fade between phrases; a
    reviewer's 「字幕形变 / 乱码」 on a unit whose burn S7 measured within tolerance (:func:`accepted_burn_units`: every
    stable phrase is the line's text, steady, no warping glyphs) is that cross-fade -- recorded only
    (``class`` RECORD_ONLY, ``crossfade_of_correct_burn``), never an owner redo, never a paid redo."""
    confirmed = any(f.get("kind") == "SKIN_SHEEN" and set(f.get("sources") or [f.get("source")])
                    & set(_SHEEN_CONFIRMING) for f in mapped)
    accepted = accepted_burn_units(mapped, accepted_burns)
    signals = oily_unit_signals(mapped)
    deshine = oily_by_deshine()
    out = []
    for f in mapped:
        if deshine and f.get("kind") == "SKIN_SHEEN":
            # v13 (owner 2026-12-14): the free S7 face de-shine fixes 「油腻」 -- recorded, no paid redo, mild or severe
            out.append({**f, "class": RECORD, "severity": "P3", "trigger": False, "owner_redo": None,
                        "oily_mild_accepted": True, "oily_deshine_handled": True, "oily_rule": OILY_DESHINE,
                        "redo_skipped": DESHINE_HANDLED,
                        "note": "recorded, handled by the free S7 face de-shine (owner 2026-12-14); no paid redo"})
            continue
        measured = opinion_burn_class(f, caption_measure, segments)
        if measured:
            # OUR_CAPTION_ROWS_V1: the local OCR (our cue text + timing) read only our own caption rows / only text
            # outside our band here -- the reviewer's burn is not a burn: recorded, never a redo or a release hold
            out.append({**f, "class": RECORD, "severity": "P3", "trigger": False, "owner_redo": None,
                        "measured_text_class": measured,
                        **({OUTSIDE_BAND_TEXT.lower(): True} if measured == OUTSIDE_BAND_TEXT else {}),
                        "note": ("local OCR read only our own caption rows here (one cue, wrapped rows included): "
                                 "not a model burn" if measured == OUR_CAPTION_ONLY else
                                 "local OCR: the only foreign text here is outside our subtitle band (prop / sign)")})
            continue
        if f.get("kind") == "BURNED_TEXT" and (not f.get("processing_kind") or f.get("prop_text")) \
                and not_a_caption_burn(f):  # PROP_TEXT_NOT_CAPTION_DRIFT_V1: a measured prop-text drift too
            out.append({**f, "class": RECORD, "severity": "P3", "trigger": False, "owner_redo": None,
                        OUTSIDE_BAND_TEXT.lower(): True,
                        "note": "text on a prop / sign / the set, outside our subtitle band: recorded only, no redo"})
            continue
        if f.get("kind") == "BURNED_TEXT" and str(f.get("unit_id") or "") in accepted \
                and f.get("source") not in (S6_SOURCE,) and not f.get("processing_kind") \
                and f.get("rerouted_from") != "PROCESSING_ARTIFACT":
            text = " ".join([str(f.get("text") or ""), *map(str, f.get("merged_text") or [])])
            if _DEFORMED_TEXT.search(text) or _CAPTION_WORDS.search(text) or stacked_subtitle_text(text):
                out.append({**f, "class": RECORD, "severity": "P3", "trigger": False,
                            CROSSFADE_OF_CORRECT_BURN.lower(): True,
                            "note": "S7 measured this unit's burned captions within tolerance (phrase by phrase, "
                                    "cross-fades between phrases): no redo, none of our subtitles there"})
                continue
        reason = owner_redo_reason(f, sheen_confirmed=confirmed, unit_signals=signals)
        if not reason and f.get("kind") == "SKIN_SHEEN":
            # OILY_BAR_V1 (owner rule B 2026-12-11): a mild 油腻 is accepted under the default terms -- recorded, no
            # paid redo from any budget, never a hold
            sources = sorted(_sources(f) | signals.get(str(f.get("unit_id") or ""), set()))
            out.append({**f, "class": RECORD, "severity": "P3", "trigger": False, "owner_redo": None,
                        "oily_mild_accepted": True, "oily_rule": OILY_MILD,
                        "note": (f"mild 油腻 ({' + '.join(sources) or 'one signal'}: fewer than {OILY_MIN_SIGNALS} "
                                 "signals with a picture judgement) -- accepted under the default terms, owner rule "
                                 "B 2026-12-11; no paid redo")})
            continue
        if not reason:
            out.append(f)
            continue
        sev = severity_of(f.get("severity"))
        out.append({**f, "owner_redo": reason, "trigger": True,
                    "severity": sev if _SEVERITY_RANK[sev] <= _SEVERITY_RANK["P1"] else "P1"})
    return out


def owner_redo_units(mapped: list[dict[str, Any]]) -> list[str]:
    return sorted({str(f["unit_id"]) for f in mapped if f.get("owner_redo") and f.get("unit_id")
                   and f.get("class") == PAID})


_TEXT_WORD = re.compile(r"字幕|文字|subtitle|caption|\btext\b", re.I)
_NEGATED = re.compile(r"未见|未出现|未发现|未发生|没有|没见|并无|无明显|不存在|并非|未漂移|未被|不等于|不是|不属于|"
                      r"不认作|不当作|不算|非(?:OCR|画面|模型|烧)|基本稳定|"
                      r"\b(?:no|not|none|never|without|nor)\b|n't", re.I)


def deformed_positively(text: str) -> bool:
    """A clause that says burned text is deformed / garbled / drifting without negating it (Mac line L01 E01,
    2026-12-08: the reviewer wrote the opening title 「非OCR所说乱码」 / 「不等于画面乱码」 -- the bare 乱码 match made it
    a paid owner burn redo, unfunded -> RELEASE_HELD:BURN_UNRESOLVED on the engine's own title)."""
    for clause in re.split(r"[。；;，,！？!?\n]|\.\s", str(text or "")):
        if _DEFORMED_TEXT.search(clause) and not _NEGATED.search(clause):
            return True
    return False


#: smeared / waxy wording of a processing-artifact finding (the SKIN_SHEEN reroute)
_SMEAR_WORDS = re.compile(r"油腻|油亮|蜡|塑料|磨皮|涂抹|糊|模糊|过度平滑|waxy|plastic|sheen|oily|smear|over-?smooth|blur",
                          re.IGNORECASE)


def names_text_positively(text: str) -> bool:
    """A clause of the finding that names on-screen text without negating it (Mac line L02 E01 VU-004, 2026-12-08:
    「全片字幕未见显示期间漂移」 -- "no subtitle drift" -- rerouted a waxy-face finding to BURNED_TEXT and held the release
    as BURN_UNRESOLVED although nothing was burned)."""
    for clause in re.split(r"[。；;，,！？!?\n]|\.\s", str(text or "")):
        if _TEXT_WORD.search(clause) and not _NEGATED.search(clause):
            return True
    return False


def route_processing(mapped: list[dict[str, Any]], derived_units: Iterable[str]) -> list[dict[str, Any]]:
    """Owner rule 2026-12-04 on reviewer findings: a PROCESSING_ARTIFACT finding (QA-PROCESSING-ARTIFACT, drift /
    waxy wording) on a unit our per-clip processing did NOT touch is the model's own take -> BURNED_TEXT (drift) or
    SKIN_SHEEN (smeared), a paid redo; a SKIN_SHEEN / 油腻 finding on a unit it DID touch also gets the free re-render
    without the processing (a PROCESSING_ARTIFACT copy, a trigger).  Returns the new list.  Pure."""
    derived = {str(u) for u in derived_units or []}
    out: list[dict[str, Any]] = []
    for f in mapped:
        uid = str(f.get("unit_id") or "")
        if f.get("kind") == "PROCESSING_ARTIFACT" and uid and uid not in derived:
            ftext = str(f.get("text") or "")
            if f.get("processing_kind") != "SUBTITLE_DRIFT" and (
                    names_text_positively(ftext) or (_TEXT_WORD.search(ftext) and not _SMEAR_WORDS.search(ftext))):
                # MEASURED_BURN_ONLY_V1 (Mac lines L02 / L03 E01, 2026-12-08): a reviewer sentence about text with no
                # measured drift is a note, never a burn -- the wording 「字幕基线基本稳定」「不认作我方字幕框漂移」
                # (no drift) and a prop document's title were rerouted to BURNED_TEXT and held both releases as
                # BURN_UNRESOLVED; only the caption-band measurement (SUBTITLE_DRIFT) or the S6 caption-like burn
                # detector makes a burn
                out.append({**f, "kind": "TEXT_NOTE", "class": RECORD, "rerouted_from": "PROCESSING_ARTIFACT",
                            "trigger": False, "note": "text mentioned by the reviewer, no measured drift / burn"})
                continue
            kind = "BURNED_TEXT" if f.get("processing_kind") == "SUBTITLE_DRIFT" else "SKIN_SHEEN"
            out.append({**f, "kind": kind, "class": fix_class(kind), "rerouted_from": "PROCESSING_ARTIFACT",
                        "trigger": True})
            continue
        out.append(f)
        if f.get("kind") == "SKIN_SHEEN" and uid in derived and not any(
                g.get("kind") == "PROCESSING_ARTIFACT" and str(g.get("unit_id") or "") == uid for g in mapped):
            out.append({**f, "kind": "PROCESSING_ARTIFACT", "class": FREE, "trigger": True,
                        "rerouted_from": "SKIN_SHEEN", "source": PROCESSING_SOURCE,
                        "text": "smeared / 油腻 on a unit our per-clip processing re-rendered: " + str(f.get("text") or "")})
    return out


def processing_units(mapped: list[dict[str, Any]]) -> list[str]:
    """Units of the PROCESSING_ARTIFACT findings (the free re-render's NALU_S7_NO_MOTION_PROCESSING_UNITS)."""
    return sorted({str(f["unit_id"]) for f in mapped if f.get("kind") == "PROCESSING_ARTIFACT" and f.get("unit_id")})


def stacked_subtitle_findings(rows: Any) -> list[dict[str, Any]]:
    """The post-S7 measurement of the final cut's caption band (av_evidence_pack OCR, kept by the must-check list as
    ``stacked_subtitles``): two stacked rows saying the same line at once -- H3's burned copy and ours (JA-01 E07
    VU-004 2026-11-22) -> BURNED_TEXT P1 at that window, a trigger of the round (measured, not opinion)."""
    out = []
    for row in rows if isinstance(rows, list) else []:
        if not isinstance(row, dict):
            continue
        w = row.get("window") or [row.get("start"), row.get("end")]
        a, b = (_num(w[0]), _num(w[1])) if isinstance(w, (list, tuple)) and len(w) == 2 else (None, None)
        if a is None:
            continue
        texts = " / ".join(str(t) for t in (row.get("texts") or [])[:2])
        out.append({"source": STACKED_SOURCE, "item": "QA-BURNED-TEXT", "kind_hint": "BURNED_TEXT", "severity": "P1",
                    "trigger": True, "window": [round(a, 3), round(b if b is not None else a, 3)],
                    "text": f"S7 measured: two stacked identical subtitle lines on screen ({texts}; similarity "
                            f"{row.get('similarity')}) -- model-burned line under ours"})
    return out


def edit_measure_findings(measure: Any) -> list[dict[str, Any]]:
    """The post-S7 edit measurement (s7_edit_invariants.measure_cut, kept by the must-check list as
    ``s7_edit_measure``) as findings of the round: fragments under the minimum shot and speakers on screen who do not
    speak -> EDIT_FRAGMENT, lines ending < 0.15 s before a cut and cuts inside a line -> DIALOGUE_TAIL_GUARD.  Free
    fixes (S7 re-edit); a finding at a cut S7 made itself (``s7_cut``) is a trigger of the round
    (:func:`triggered`), one inside the video model's own take is recorded with it -- except a fragment of the video
    model's own internal cut that S7 did not trim (h3_internal_cut_trim, device 1101 E24): P1 and a trigger."""
    if not isinstance(measure, dict):
        return []
    out = []
    for key, kind, what in (("fragments", "EDIT_FRAGMENT", "shot shorter than the minimum shot"),
                            ("speaker_not_speaking", "EDIT_FRAGMENT", "speaker on screen who does not speak"),
                            ("tail_gaps", "DIALOGUE_TAIL_GUARD", "line ends right at the cut"),
                            ("mid_line_cuts", "DIALOGUE_TAIL_GUARD", "cut inside a spoken line")):
        for row in (measure.get(key) or [])[:20]:
            if not isinstance(row, dict):
                continue
            if key in ("fragments", "speaker_not_speaking"):
                a, b = _num(row.get("start")), _num(row.get("end"))
                detail = f"{row.get('seconds')} s, speech {row.get('speech_seconds')} s"
            elif key == "tail_gaps":
                a = b = _num(row.get("next_cut"))
                detail = f"gap {row.get('gap_seconds')} s after the line ending at {row.get('line_end')}"
            else:
                a = b = _num(row.get("at"))
                detail = f"line {row.get('line_start')}-{row.get('line_end')}"
            h3_fragment = key == "fragments" and not row.get("s7_cut")
            out.append({"source": EDIT_SOURCE, "item": "QA-EDIT-FRAGMENT" if kind == "EDIT_FRAGMENT"
                        else "QA-DIALOGUE-TAIL-CUT", "kind_hint": kind, "severity": "P1" if h3_fragment else "P2",
                        "s7_cut": bool(row.get("s7_cut")), **({"trigger": True} if h3_fragment else {}),
                        "text": f"S7 measured: {what} ({detail})" + ("" if row.get("s7_cut") else
                                                                       " inside the video model's own take"),
                        **({"window": [round(a, 3), round(b if b is not None else a, 3)]} if a is not None else {}),
                        **({"unit_id": str(row["unit_id"])} if row.get("unit_id") else {})})
    return out


def s6_unresolved_findings(rows: Any) -> list[dict[str, Any]]:
    """S6 retries that did not clear the unit (``s6_burn_unresolved`` of the must-check list, from the S6 wave state):
    the kept take still shows the identity sheet (REFERENCE_SHEET_LEAK, P0) or model-burned text -- in our subtitle
    band P1 (it stacks under our caption, E04 VU-004) and a trigger (E07 VU-004), elsewhere -- or when S7 suppressed
    our copy because the strict check proved the burned line is exactly the cue's line (``duplicate_suppressed`` with
    ``strict_burn_verdicts`` ACCEPT_CORRECT, 2026-11-23) -- P2.  Findings of their unit."""
    out = []
    for row in rows if isinstance(rows, list) else []:
        if not isinstance(row, dict) or not row.get("unit_id"):
            continue
        if row.get("camera_wobble") and not row.get("burned_text"):
            # the kept take of a locked-off unit still moves the set with the actor (S6 wobble retry exhausted)
            out.append({"source": S6_SOURCE, "item": "QA-CAMERA-WOBBLE", "unit_id": str(row["unit_id"]),
                        "severity": "P2", "kind_hint": "CAMERA_WOBBLE",
                        "text": "S6: the kept take still moves the background with the actor (camera wobble, "
                                f"{row.get('severity') or 'measured'}) after {int(row.get('retries') or 0)} retries "
                                f"({row.get('reason') or 'unresolved'})"})
            continue
        sheet = bool(row.get("sheet_leak"))
        in_band = bool(row.get("residual_in_subtitle_band"))
        # JA-01 E07 VU-004 (2026-11-22): the burned line IS the cue's line -> S7 suppressed our copy, the viewer reads
        # it once (P2, a redo only if the budget is left); any other in-band text stacks next to our caption (P1, and
        # a trigger of the round on its own: the round must not depend on a reviewer noticing it)
        # owner 2026-11-23 (E24 review): "suppressed" only on the STRICT verdict -- S7 proved the burned text is
        # exactly the cue's line (ACCEPT_CORRECT) and rejected no line of the unit; a wrong / unstable / unchecked
        # burned line in the band stacks with our kept caption: P1 and a trigger
        verdicts = [str(v) for v in row.get("strict_burn_verdicts") or []]
        suppressed = (bool(row.get("duplicate_suppressed")) and "ACCEPT_CORRECT" in verdicts
                      and not any(v.startswith("REJECT") for v in verdicts))
        # SCENE_CHUNK option A (owner 2026-12-01): the chunk's correct burned dialogue replaced our subtitles -- the
        # viewer reads each line once, nothing stacks (P2, never a trigger); a REJECT line keeps the old rule
        chunk_off = (bool(row.get("scene_chunk_captions_off"))
                     and any(v in ("ACCEPT_CORRECT", "ACCEPT_PARTIAL") for v in verdicts)
                     and not any(v.startswith("REJECT") for v in verdicts))
        # owner 2026-12-05 (焚骨宴 E03): S7 draws none of our subtitles in a unit with any burn; a burn within
        # tolerance (all lines accepted / not burned) is simply accepted (P2), one beyond it (a REJECT, or no strict
        # verdict at all) is the owner's burn redo (``beyond_tolerance`` -> owner_redo WRONG_BURN, from the reserve)
        within = (any(v in ("ACCEPT_CORRECT", "ACCEPT_PARTIAL") for v in verdicts)
                  and not any(v.startswith("REJECT") for v in verdicts))
        suppressed = suppressed or chunk_off or within
        stacks = in_band and not suppressed and not sheet
        outside = not in_band and not sheet and not row.get("residual_text_band_unknown")
        out.append({**({"outside_subtitle_band": True} if outside else {}), "source": S6_SOURCE, "item": "QA-REFERENCE-SHEET-LEAK" if sheet else "QA-BURNED-TEXT",
                    "unit_id": str(row["unit_id"]),
                    "severity": "P0" if sheet else "P1" if stacks else "P2",
                    "kind_hint": "REFERENCE_SHEET_LEAK" if sheet else "BURNED_TEXT",
                    **({"trigger": True, "beyond_tolerance": True} if stacks else {}),
                    # #303's strict decisions travel with the finding: the release hold reads them (burn_accepted)
                    **({"strict_burn_verdicts": verdicts} if verdicts else {}),
                    **({"duplicate_suppressed": True} if suppressed else {}),
                    **({"scene_chunk_captions_off": True} if chunk_off else {}),
                    "text": ("S6: the kept take still shows the identity reference sheet" if sheet else
                             "S6: the kept take still carries model-burned text"
                             + (" in the subtitle band" if in_band else "")
                             + (" (SCENE_CHUNK: the chunk's dialogue is burned correctly; our subtitles are off "
                                "for the chunk)" if chunk_off else
                                " (the burned line is the cue's line: our copy was suppressed in S7)"
                                if suppressed else " (beyond tolerance: our subtitles are off there; burn redo)"
                                if stacks else ""))
                    + f" after {int(row.get('retries') or 0)} retries ({row.get('reason') or 'unresolved'})"})
    return out


def unit_at(segments: list[dict[str, Any]], window: list[float] | None) -> dict[str, Any] | None:
    """The release-timeline segment a finding falls in (largest overlap of its window; a point picks its segment)."""
    if not window:
        return None
    t0, t1 = float(window[0]), float(window[1])
    best, best_overlap = None, -1.0
    for seg in segments or []:
        a, b = _num(seg.get("output_start")), _num(seg.get("output_end"))
        if a is None or b is None or not seg.get("unit_id"):
            continue
        if t0 == t1:
            if a <= t0 < b or (t0 == b and seg is segments[-1]):
                return seg
            continue
        overlap = min(b, t1) - max(a, t0)
        if overlap > best_overlap and overlap > 0:
            best, best_overlap = seg, overlap
    return best


TAIL_OWNER_S = 0.5


def tail_owner(segments: list[dict[str, Any]], window: list[float] | None) -> dict[str, Any] | None:
    """A clipped line tail reported at (or just after) a cut belongs to the OUTGOING unit: a point within
    TAIL_OWNER_S after a segment boundary maps to the segment that ends there."""
    if not window:
        return None
    t = float(window[0])
    for prev, seg in zip(segments or [], (segments or [])[1:]):
        a = _num(seg.get("output_start"))
        if a is not None and prev.get("unit_id") and a <= t <= a + TAIL_OWNER_S:
            return prev
    return None


def map_findings(findings: list[dict[str, Any]], segments: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Each finding with its kind, fix class and (when it has a time) the unit and that unit's on-screen seconds."""
    out = []
    for f in findings:
        kind = f.get("kind_hint") or classify(f.get("item"), f.get("text") or "")
        row = {**{k: v for k, v in f.items() if k != "kind_hint"}, "kind": kind, "class": fix_class(kind)}
        if row["class"] == PAID and kind not in NOTICE_EXEMPT and row.get("viewer_notice") not in (None, NOTICED):
            row.update({"class": RECORD, "not_bought": NOT_NOTICED})
        seg = (tail_owner(segments, f.get("window")) if kind == "DIALOGUE_TAIL_GUARD" else None) \
            or unit_at(segments, f.get("window"))
        if seg is None and f.get("unit_id"):  # a unit-level finding (S6): its segment gives the window
            seg = next((s for s in segments or [] if str(s.get("unit_id")) == str(f["unit_id"])
                        and _num(s.get("output_start")) is not None and _num(s.get("output_end")) is not None), None)
            if seg is not None and not f.get("window"):
                row["window"] = [round(float(seg["output_start"]), 3), round(float(seg["output_end"]), 3)]
        if seg is not None:
            row["unit_id"] = str(seg["unit_id"])
            if f.get("window") and float(f["window"][0]) - float(seg["output_start"]) <= OPENING_S:
                row["at_unit_opening"] = True
            row["on_screen_seconds"] = round(float(seg["output_end"]) - float(seg["output_start"]), 3)
        out.append(row)
    return out


CONFIRMED_SOURCES = ("QA_CHECKLIST_REVIEWER", "GEMINI_CONFIRMED")
#: which copy of a duplicated finding is kept (confirmed must-check first, so the trigger rule is unchanged)
SOURCE_RANK = {"QA_CHECKLIST_REVIEWER": 0, "GEMINI_CONFIRMED": 1, "REVIEW_HARD_FAIL": 2, "REVIEW_PROBLEM": 3,
               S6_SOURCE: 4, STACKED_SOURCE: 5, EDIT_SOURCE: 6, PLAN_SOURCE: 7, SPEECH_SOURCE: 8,
               PROCESSING_SOURCE: 9, SHEEN_SOURCE: 10}
DEDUPE_S = 1.0
_SEVERITY_RANK = {"P0": 0, "P1": 1, "P2": 2, "P3": 3}
#: a confirmed finding without a severity (must-check DEFECT, hard fail) ranks as P1
DEFAULT_SEVERITY = "P1"
_SEVERITY_WORDS = {"CRITICAL": "P0", "BLOCKER": "P0", "BLOCKING": "P0", "SEVERE": "P1", "HIGH": "P1", "MAJOR": "P1",
                   "MEDIUM": "P2", "MODERATE": "P2", "NORMAL": "P2", "LOW": "P3", "MINOR": "P3", "TRIVIAL": "P3"}


def severity_of(value: Any) -> str:
    """P0..P3 of a finding's severity (P-labels, or critical / high / medium / low words); DEFAULT_SEVERITY if none."""
    raw = str(value or "").strip().upper()
    if raw in _SEVERITY_RANK:
        return raw
    m = re.match(r"^P\s*([0-3])\b", raw)
    if m:
        return f"P{m.group(1)}"
    return _SEVERITY_WORDS.get(raw, DEFAULT_SEVERITY)


def _defect_seconds(f: dict[str, Any]) -> float:
    """On-screen seconds of one finding: its window (clipped to its unit), else its unit's on-screen seconds."""
    unit_s = float(f.get("on_screen_seconds") or 0)
    w = f.get("window")
    if isinstance(w, (list, tuple)) and len(w) == 2 and _num(w[0]) is not None and _num(w[1]) is not None:
        span = max(0.0, float(w[1]) - float(w[0]))
        if span > 0:
            return round(min(span, unit_s) if unit_s else span, 3)
    return unit_s


def _near(a: list[float] | None, b: list[float] | None, tol: float = DEDUPE_S) -> bool:
    """Two windows within ``tol`` seconds of each other (overlap after widening each by tol/2 per side)."""
    if not a or not b:
        return False
    return float(a[0]) - tol <= float(b[1]) and float(b[0]) <= float(a[1]) + tol


def same_finding(a: dict[str, Any], b: dict[str, Any], tol: float = DEDUPE_S) -> bool:
    """Same kind, and the same time window (+-tol) -- or, both without a time, the same unit (or none)."""
    if a.get("kind") != b.get("kind"):
        return False
    if a.get("unit_level") or b.get("unit_level"):
        # a per-unit measurement (its window is the whole unit): the same unit only -- adjacent units' windows touch
        return bool(a.get("unit_id")) and a.get("unit_id") == b.get("unit_id")
    if a.get("window") and b.get("window"):
        return _near(a["window"], b["window"], tol)
    if not a.get("window") and not b.get("window"):
        return a.get("unit_id") == b.get("unit_id")
    return False


def dedupe(mapped: list[dict[str, Any]], tol: float = DEDUPE_S) -> list[dict[str, Any]]:
    """One finding per (kind, time window +-1 s): the must-check checklist path, the confirmed Gemini path and the
    score report's problems often describe the same defect (E18 2026-11-20: 15 problems counted as 30).  The copy
    from the highest-ranked source is kept, with every source, the merged count and the most severe severity."""
    ordered = sorted(enumerate(mapped), key=lambda r: (SOURCE_RANK.get(str(r[1].get("source")), 9), r[0]))
    kept: list[tuple[int, dict[str, Any]]] = []
    for index, f in ordered:
        match = next((k for _i, k in kept if same_finding(k, f, tol)), None)
        if match is None:
            kept.append((index, {**f, "sources": list(f.get("sources") or [f.get("source")])}))
            continue
        match["sources"] = list(dict.fromkeys([*match["sources"], *(f.get("sources") or [f.get("source")])]))
        match["merged"] = int(match.get("merged") or 1) + int(f.get("merged") or 1)
        if f.get("text") and f["text"] not in str(match.get("text") or ""):
            match.setdefault("merged_text", []).append(str(f["text"])[:240])
        sev = [x for x in (match.get("severity"), f.get("severity")) if x]
        if sev:
            match["severity"] = min(sev, key=lambda x: _SEVERITY_RANK.get(str(x).upper(), 9))
        if match.get("window") and f.get("window"):
            match["window"] = [min(match["window"][0], f["window"][0]), max(match["window"][1], f["window"][1])]
        # the S7 burn measurement travels with the kept copy (owner 2026-12-05: within / beyond tolerance)
        for key in ("strict_burn_verdicts", "beyond_tolerance"):
            if f.get(key) and not match.get(key):
                match[key] = f[key]
    return [f for _i, f in sorted(kept, key=lambda r: r[0])]


# --------------------------------------------------------------------------------------- reconciliation
RESOLVED = "RESOLVED"
PERSISTS = "PERSISTS"
UNVERIFIED = "UNVERIFIED"
NEW = "NEW"
RECONCILE_S = 1.5


def _same_defect(first: dict[str, Any], second: dict[str, Any]) -> bool:
    """A second-review finding is the first one again: same kind, and the same unit or a window within
    RECONCILE_S (a re-cut moves timestamps a little; a unit redo keeps the unit id)."""
    if first.get("kind") != second.get("kind"):
        return False
    if first.get("unit_id") and first.get("unit_id") == second.get("unit_id"):
        return True
    if first.get("window") and second.get("window"):
        return _near(first["window"], second["window"], RECONCILE_S)
    return not first.get("window") and not second.get("window") and not first.get("unit_id") \
        and not second.get("unit_id")


def reconcile(first: list[dict[str, Any]], second: list[dict[str, Any]] | None,
              scope: dict[str, Any] | None = None) -> dict[str, Any]:
    """Each (deduped) first-review finding marked RESOLVED / PERSISTS / UNVERIFIED against the (deduped) second
    review, plus the second review's NEW findings.  ``second`` None = no second review of a new cut: everything is
    UNVERIFIED.  A first finding with neither a time nor a unit cannot be matched and stays UNVERIFIED unless a
    second finding of its kind has no time either.  "unresolved" = PERSISTS + NEW (distinct).

    ``scope`` (owner 2026-12-07): the FOCUSED second Gemini review (:func:`second_review_scope`, recorded as
    ``second_review_focus`` of gemini_review.json) re-watched only the redone units, the ending and the sound.  A first
    finding it did not re-watch (:func:`scope_covers`) and nobody re-reported is the same, unchanged picture: it
    PERSISTS (``carried`` NOT_RE_REVIEWED_UNCHANGED), never RESOLVED by absence."""
    rows: list[dict[str, Any]] = []
    used: set[int] = set()
    keep = ("kind", "class", "unit_id", "window", "source", "sources", "severity", "text", "voice_check",
            "tail_cause", "burn_check")

    def view(f: dict[str, Any]) -> dict[str, Any]:
        out = {k: f.get(k) for k in keep if f.get(k) not in (None, [], "")}
        if "text" in out:
            out["text"] = str(out["text"])[:240]
        return out

    for f in first or []:
        if second is None:
            rows.append({**view(f), "status": UNVERIFIED, "reason": "NO_SECOND_REVIEW_OF_A_NEW_CUT"})
            continue
        match = next((i for i, g in enumerate(second) if i not in used and _same_defect(f, g)), None)
        if match is not None:
            used.add(match)
            rows.append({**view(f), "status": PERSISTS, "second": view(second[match])})
        elif not f.get("window") and not f.get("unit_id"):
            rows.append({**view(f), "status": UNVERIFIED, "reason": "NO_TIME_OR_UNIT_TO_MATCH"})
        elif scope and not scope_covers(scope, f):
            rows.append({**view(f), "status": PERSISTS, "carried": NOT_RE_REVIEWED})
        else:
            rows.append({**view(f), "status": RESOLVED})
    new = [{**view(g), "status": NEW} for i, g in enumerate(second or []) if i not in used]
    counts = {status: sum(1 for r in rows if r["status"] == status) for status in (RESOLVED, PERSISTS, UNVERIFIED)}
    counts[NEW] = len(new)
    unresolved_rows = [r for r in rows if r["status"] == PERSISTS] + new
    return {"first_findings": len(first or []), "second_findings": None if second is None else len(second),
            "counts": counts, "unresolved_count": len(unresolved_rows), "rows": rows, "new": new}


# --------------------------------------------------------------------------------------- focused second review
# Owner 2026-12-07 (焚骨宴 E06 on device ...0301: the second Gemini review re-watched the whole 121 s episode with four
# Pro passes, 60 credits, after a round that redid 6 of 10 units): after the free fix round the second review covers
# only the redone / re-rendered units (one montage of their windows), the episode ending (pass E) and -- where the
# round changed the sound or re-rendered a unit -- the full-episode sound pass (C, Flash).  The first review is
# unchanged.  Owner redo rules still hold: an oily / deformed-burn unit is redone, so it is in the montage.
NOT_RE_REVIEWED = "NOT_RE_REVIEWED_UNCHANGED"
SECOND_REVIEW_ENV = "NALU_GEMINI_SECOND_REVIEW"   # "full" = the old whole-episode second review
#: free fixes that change the whole cut's picture / edit: the second review stays a full one
GLOBAL_FREE_KINDS = ("SUBTITLE_WRAP",)
#: free whole-cut RE-EDITS (2026-12-08, 焚骨宴 E07 on device ...0301: the round's EDIT_FRAGMENT re-edit sent the second
#: review back to the whole 117 s episode -- five Pro passes, 54.5 credits -- though only 8 units were re-rendered and
#: their montage was 72 % of the cut).  A re-edit moves cut points and shot lengths; no picture changes.  What it fixes
#: (fragments, a silent speaker on screen, a line cut at a cut) is re-measured objectively on the new cut by S7's edit
#: measurement, and the full-episode sound pass C hears every cut: it keeps the review FOCUSED and brings C.
RECUT_FREE_KINDS = ("EDIT_FRAGMENT",)
#: free fixes that change only the sound (the full-episode sound pass re-checks them)
SOUND_FREE_KINDS = ("AUDIO_SMOOTHING", "BGM_FADES", "DIALOGUE_TAIL_GUARD")
#: finding kinds the sound pass (C) re-checks over the whole episode
SOUND_KINDS = frozenset({"AUDIO_SMOOTHING", "BGM_FADES", "DIALOGUE_TAIL_GUARD", "SFX", "VOICE", "VOICE_GENDER_MISMATCH",
                         "ASR_MISMATCH", "EXTRA_SPEECH"})
#: kinds of the identity / continuity pass (B): B joins the montage when a redone unit had one
IDENTITY_KINDS = frozenset({"FACE_DRIFT", "COSTUME_IDENTITY", "REFERENCE_SHEET_LEAK", "LOOKALIKE", "CONTINUITY"})
#: kinds only the director pass (D) judges: D joins the montage for a PLAN_MISMATCH redo; else they are not re-watched
DIRECTOR_KINDS = frozenset({"PLAN_MISMATCH", "PACING", "SHOT_GRAMMAR", "STORY", "HOOK", "EMOTION",
                            "SUBTITLE_READABILITY", "ACTING_MONOTONY"})
#: kinds the tail pass (E: gemini_review_passes.TAIL_CLASSES through ITEM_KIND) re-checks in the last seconds
TAIL_KINDS = frozenset({"EDIT_FRAGMENT", "VOICE", "CAMERA_WOBBLE", "FACE_DRIFT", "AI_ARTIFACT", "BURNED_TEXT",
                        "DIALOGUE_TAIL_GUARD", "HOOK", "STORY", "ACTING_MONOTONY", "PLAN_MISMATCH", "SILENT_MOUTH"})
FOCUS_PAD_S = 0.5
FOCUS_JOIN_GAP_S = 1.0
#: a montage this close to the whole episode saves nothing: review the whole episode as before
FOCUS_MAX_SHARE = 0.85
TAIL_SECONDS = 28.0


def second_review_mode(environ: dict[str, str] | None = None) -> str:
    raw = str((os.environ if environ is None else environ).get(SECOND_REVIEW_ENV) or "focused").strip().lower()
    return "full" if raw in ("full", "off", "0", "false", "whole") else "focused"


def second_review_units(record: dict[str, Any]) -> list[str]:
    """The units the round re-rendered / re-cut: paid redos, free re-renders without processing, static splits."""
    units = [str(r.get("unit_id")) for r in (record.get("paid") or {}).get("selected") or [] if r.get("unit_id")]
    units += processing_units(record.get("findings") or [])
    units += [str(a.get("unit_id")) for a in record.get("free_actions") or []
              if a.get("kind") == "STATIC_SHOT_SPLIT" and a.get("status") == "PLANNED" and a.get("unit_id")]
    return list(dict.fromkeys(units))


def second_review_scope(record: dict[str, Any] | None, segments: list[dict[str, Any]] | None, duration: float, *,
                        tail_seconds: float = TAIL_SECONDS,
                        environ: dict[str, str] | None = None) -> dict[str, Any] | None:
    """What the second Gemini review of the fix round's NEW cut watches, or None = the whole episode (as before):

    * ``windows`` -- the redone units' windows in the new cut (``segments``: its release timeline), padded by
      FOCUS_PAD_S and joined across gaps under FOCUS_JOIN_GAP_S, reviewed as ONE montage by pass A (picture / oily
      faces / burned text), plus B when a unit was redone for identity / costume and D for a PLAN_MISMATCH redo;
    * ``full`` -- C (sound, Flash) over the whole episode when the round re-mixed (a sound fix or any re-rendered unit);
    * ``tail`` -- E (the last ``tail_seconds``, the ending) always.

    None (whole-episode review) when the mode is ``full``, the round applied a whole-cut free fix
    (GLOBAL_FREE_KINDS), a redone unit is not in the new cut, or the montage would cover FOCUS_MAX_SHARE of it.  A
    free re-edit (RECUT_FREE_KINDS) stays focused and adds the full sound pass C (``recut_kinds``)."""
    record = record if isinstance(record, dict) else {}
    if second_review_mode(environ) == "full" or not duration or duration <= 0:
        return None
    free = {str(a.get("kind")) for a in record.get("free_actions") or []
            if a.get("status") in ("PLANNED", "APPLIED_ON_S7_RERUN")}
    if free & set(GLOBAL_FREE_KINDS):
        return None
    units = second_review_units(record)
    by_unit: dict[str, list[tuple[float, float]]] = {}   # a split unit has several segments
    for seg in segments or []:
        if seg.get("unit_id") and _num(seg.get("output_start")) is not None and _num(seg.get("output_end")) is not None:
            by_unit.setdefault(str(seg["unit_id"]), []).append((float(seg["output_start"]), float(seg["output_end"])))
    if any(u not in by_unit for u in units):
        return None
    spans = sorted((max(0.0, a - FOCUS_PAD_S), min(float(duration), b + FOCUS_PAD_S)) for u in units
                   for a, b in by_unit[u])
    windows: list[list[float]] = []
    for a, b in spans:
        if windows and a - windows[-1][1] < FOCUS_JOIN_GAP_S:
            windows[-1][1] = max(windows[-1][1], b)
        else:
            windows.append([a, b])
    windows = [[round(a, 2), round(b, 2)] for a, b in windows]
    covered = sum(b - a for a, b in windows)
    if covered >= FOCUS_MAX_SHARE * float(duration):
        return None
    # what the units were REDONE for (a record-only finding on a redone unit does not bring its pass back)
    kinds = {str(k) for r in (record.get("paid") or {}).get("selected") or []
             for k in (r.get("kinds") or [r.get("kind")]) if k}
    montage = (["A"] + (["B"] if kinds & IDENTITY_KINDS else []) + (["D"] if "PLAN_MISMATCH" in kinds else [])
               if units else [])
    full = ["C"] if units or free & (set(SOUND_FREE_KINDS) | set(RECUT_FREE_KINDS)) else []
    tail_start = max(0.0, float(duration) - float(tail_seconds))
    tail_units = sorted(u for u, spans_ in by_unit.items() if any(b > tail_start for _a, b in spans_))
    excluded = sorted((IDENTITY_KINDS if "B" not in montage else set())
                      | (DIRECTOR_KINDS if "D" not in montage else set()))
    return {"mode": "FOCUSED", "units": units, "windows": windows, "montage_seconds": round(covered, 2),
            "duration": round(float(duration), 2), "passes": {"montage": montage, "full": full, "tail": ["E"]},
            "tail_window": [round(tail_start, 2), round(float(duration), 2)], "tail_units": tail_units,
            "unit_kinds_not_rewatched": excluded, "sound_full": bool(full),
            "recut_kinds": sorted(free & set(RECUT_FREE_KINDS))}


def scope_covers(scope: dict[str, Any], finding: dict[str, Any]) -> bool:
    """The focused second review re-watched this (first-review) finding: its unit is in the montage (and its kind's
    pass ran there), its kind is a sound kind and the sound pass ran over the whole episode, or it sits in a tail
    unit and the tail pass checks its kind.  No unit = not decidable here: treated as re-watched (old behaviour)."""
    kind, uid = str(finding.get("kind") or ""), finding.get("unit_id")
    if not uid:
        return True
    if kind in set(scope.get("recut_kinds") or []):
        return True  # the whole cut was re-edited for it: S7's edit measurement and pass C re-checked every cut
    if str(uid) in {str(u) for u in scope.get("units") or []} and kind not in set(scope.get("unit_kinds_not_rewatched")
                                                                               or []):
        return True
    if scope.get("sound_full") and kind in SOUND_KINDS:
        return True
    return str(uid) in {str(u) for u in scope.get("tail_units") or []} and kind in TAIL_KINDS


def triggered(rejected: bool, mapped: list[dict[str, Any]]) -> bool:
    """A REJECT_RECUT verdict, or a PASS with a confirmed must-check DEFECT (reviewer DEFECT / confirmed Gemini
    finding), or a post-S7 edit measurement at a cut S7 made (a fragment / silent speaker / clipped line the free
    re-edit can fix), or a MEASURED visible duplicate line (JA-01 E07 VU-004 2026-11-22: an S6-UNRESOLVED burned line
    stacking with our caption, two stacked identical caption rows in the final cut -- ``trigger``).  A PASS whose
    report merely lists problems is not a trigger, nor is a mild 「油腻」 accepted under the default terms
    (OILY_BAR_V1, owner rule B 2026-12-11)."""
    return bool(rejected) or any((f.get("source") in CONFIRMED_SOURCES and not f.get("oily_mild_accepted"))
                                 or (f.get("source") == EDIT_SOURCE and f.get("s7_cut"))
                                 or (f.get("source") in (S6_SOURCE, STACKED_SOURCE, EDIT_SOURCE, PLAN_SOURCE,
                                                         SPEECH_SOURCE, PROCESSING_SOURCE)
                                     and f.get("trigger"))
                                 # owner 2026-12-04: a smeared / drifting unit is always redone (any path)
                                 or (f.get("kind") == "PROCESSING_ARTIFACT" and f.get("trigger"))
                                 # v10: an owner redo (「油腻」 face, deformed / drifting burned text) on any path
                                 or (f.get("owner_redo") and f.get("trigger"))
                                 for f in mapped)


def actionable(mapped: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return [f for f in mapped if f["class"] == FREE or (f["class"] == PAID and f.get("unit_id"))]


def needs_round(rejected: bool, mapped: list[dict[str, Any]]) -> bool:
    """A round runs on a trigger -- but only when something can be acted on (else the line records and proceeds)."""
    return triggered(rejected, mapped) and bool(actionable(mapped))


# ------------------------------------------------------------------------------------------------ paid plan
def plan_paid(mapped: list[dict[str, Any]], *, budget: int, headroom: int | None,
              unit_cost: Callable[[str], int], eligible: Callable[[str], str | None] | None = None,
              unit_order: list[str] | None = None, owner_budget: int = 0) -> dict[str, Any]:
    """One redo per unit, ranked by severity first (P0 before anything else; the unit's most severe finding), then
    by the owner's kind order (burned text, reference sheet, costume / identity, face drift, ...), then by the
    defect's on-screen seconds (the unit's finding windows summed, capped at the unit), then the cut order (JA-01 E04
    2026-11-21: two P0 units lost the budget to P2 burned-text units).

    ``eligible(uid)`` returns a skip reason or None.  The allowance is min(budget, headroom); a unit that does not
    fit is skipped (``BUDGET_CAP``) and cheaper ones after it may still fit.  Pure.

    v10 (owner rule 2026-12-04): units with an ``owner_redo`` finding go first, paid from ``owner_budget`` and then
    from ``budget`` (all inside the headroom); every other unit only from what is left of ``budget``.  An owner unit
    that still does not fit is skipped ``OWNER_REDO_UNFUNDED``."""
    order = {uid: i for i, uid in enumerate(unit_order or [])}
    units: dict[str, dict[str, Any]] = {}
    unlocated = []
    for f in mapped:
        if f["class"] != PAID:
            continue
        uid = f.get("unit_id")
        if not uid:
            unlocated.append({"kind": f["kind"], "reason": "NO_UNIT_FOR_FINDING", "source": f.get("source")})
            continue
        row = units.setdefault(uid, {"unit_id": uid, "kinds": [], "on_screen_seconds": f.get("on_screen_seconds") or 0,
                                     "severity": "P3", "defect_seconds": 0.0})
        if f["kind"] not in row["kinds"]:
            row["kinds"].append(f["kind"])
        if f.get("owner_redo"):
            reasons = row.setdefault("owner_redo", [])
            if f["owner_redo"] not in reasons:
                reasons.append(f["owner_redo"])
        sev = severity_of(f.get("severity"))
        if _SEVERITY_RANK[sev] < _SEVERITY_RANK[row["severity"]]:
            row["severity"] = sev
        row["defect_seconds"] = round(float(row["defect_seconds"]) + _defect_seconds(f), 3)
    for row in units.values():
        row["kinds"].sort(key=lambda k: PAID_PRIORITY[k])
        row["kind"] = row["kinds"][0]
        if row["on_screen_seconds"]:
            row["defect_seconds"] = min(float(row["defect_seconds"]), float(row["on_screen_seconds"]))
    ranked = sorted(units.values(), key=lambda r: (0 if r.get("owner_redo") else 1, _SEVERITY_RANK[r["severity"]],
                                                   PAID_PRIORITY[r["kind"]], -float(r["defect_seconds"] or 0),
                                                   order.get(r["unit_id"], 10 ** 6), r["unit_id"]))
    owner_budget = max(0, int(owner_budget or 0))
    total = int(budget) + owner_budget
    allowance = total if headroom is None else min(total, max(0, int(headroom)))
    spent = owner_spent = 0
    selected, skipped = [], list(unlocated)
    for row in ranked:
        reason = eligible(row["unit_id"]) if eligible else None
        if reason:
            skipped.append({**row, "reason": reason})
            continue
        cost = int(unit_cost(row["unit_id"]))
        owner = bool(row.get("owner_redo"))
        # an ordinary redo never eats the owner reserve: it fits in the round's budget beyond the owner overflow
        regular_used = (spent - owner_spent) + max(0, owner_spent - owner_budget)
        fits = (spent + cost <= allowance) and (owner or regular_used + cost <= int(budget))
        if not fits:
            left = allowance - spent if owner else min(allowance - spent, int(budget) - regular_used)
            skipped.append({**row, "reason": OWNER_REDO_UNFUNDED if owner else "BUDGET_CAP", "cost": cost,
                            "allowance_left": left})
            continue
        spent += cost
        if owner:
            owner_spent += cost
        selected.append({**row, "cost": cost})
    return {"selected": selected, "skipped": skipped, "planned_credits": spent, "allowance": allowance,
            "budget_cap": int(budget), "owner_budget": owner_budget, "owner_planned_credits": owner_spent,
            "headroom": headroom}


# ------------------------------------------------------------------------------- redo value (FINAL_FIX_REDO_VALUE_V1)
#: 焚骨宴 E11 (device ...0301, 2026-12-13): 52.09 cr of final-fix redos, 4 of 5 still PERSISTS.  Measured on the
#: line's E03-E11 final-fix records (second review vs first): of the paid redos, the share whose defect the second
#: review no longer found.  A re-roll with one appended sentence only moves what H3 can be told to change:
#:   * SKIN_SHEEN 1/21 -- the matte-skin sentence was already in every prompt's style line, the identity reference
#:     sheets carry the studio forehead / nose highlight, and every take of the same face drew it again;
#:   * a missing line by ASR (EXTRA_SPEECH "missing sentence") 0/5 -- 3 of the 5 were the line spoken and written
#:     in same-sounding characters (按府规 -> 案服归; HOMOPHONE_LINE_MATCH_V1 now hears them), the other two a line
#:     head lost at the cut;
#:   * PLAN_MISMATCH 4/9 -- 4/8 on a unit's first correction, 0/1 when its S6 redo had already corrected the same
#:     thing (E11 VU-011: third take of the same overloaded beat);
#:   * BURNED_TEXT 4/10, COSTUME_IDENTITY 2/2, SILENT_MOUTH 1/1.
#: SKIN_SHEEN stays bought (OWNER_KEPT, owner rule B: a clearly bad 油腻 is fixed).  Otherwise a finding of a
#: low-yield kind, or a correction the unit's S6 redo already made (the redo sentence would repeat
#: it), or a sentence already in the prompt is RECORDED (knowledge base, unresolved list), never a paid redo.  A unit
#: keeps its redo for any finding that still has one; the other kinds' sentences ride along with it.
REDO_FIX_RATE = {"SKIN_SHEEN": (1, 21), "LINE_MISSING": (0, 5), "PLAN_MISMATCH": (4, 9), "BURNED_TEXT": (4, 10),
                 "COSTUME_IDENTITY": (2, 2), "SILENT_MOUTH": (1, 1)}
LOW_YIELD_ENV = "NALU_FINAL_FIX_LOW_YIELD_KINDS"
#: below this measured fix rate a paid redo is not bought (SKIN_SHEEN 5 %, LINE_MISSING 0 %)
LOW_YIELD_MAX_RATE = 0.15
LOW_YIELD = "LOW_FIX_RATE"
#: a wrong face / costume already there when the unit opens, in a series whose takes open on their start frame (the
#: six-section prompts: 9 of 9 on 焚骨宴 E14): the start frame carries it, and a redo sends the same start frame again
#: (E14 VU-005 and VU-007, 2026-12-16: 30 credits for the same two faces)
IN_START_FRAME = "IN_START_FRAME"
OPENING_S = 0.4
REPEAT_CORRECTION = "REPEAT_OF_S6_CORRECTION"
NO_PROMPT_DELTA = "NO_PROMPT_DELTA"
#: the unit's S6 redo-revision finding codes (h3_redo_revision.findings: video Q2 / scene-chunk line QA) -> the
#: final-fix kind whose sentence would only say the same thing again
S6_CORRECTED = {
    "PLAN_MISMATCH": ("beat_missing", "invented_person", "role_reversed", "face_count", "wrong_location"),
    "LINE_MISSING": ("line_missing", "line_extra_speech", "line_incomplete"),
    "SKIN_SHEEN": ("skin_sheen", "skin_finish_natural", "unmotivated_shiny_skin"),
    "FACE_DRIFT": ("wrong_face",),
    "VOICE_GENDER_MISMATCH": ("line_wrong_voice",),
}
#: kinds whose redo sentence changes between takes (burn retries) or carries the unit's own pins (costume): never
#: a "no prompt delta"
_VARYING_SENTENCE = frozenset({"BURNED_TEXT", "COSTUME_IDENTITY"})
#: owner rule B (2026-12-11): a CLEARLY bad 油腻 (OILY_BAR_V1; mild ones are already oily_mild_accepted RECORD) is
#: still fixed -- its one video redo is kept despite the 1/21 rate (neither LOW_FIX_RATE nor a repeat of the S6
#: correction) until a matte-keyframe path exists; only NO_PROMPT_DELTA (a sentence already in the prompt) skips it
OWNER_KEPT = frozenset({"SKIN_SHEEN"})


def low_yield_kinds(env: dict[str, str] | None = None) -> frozenset[str]:
    """The redo families not bought: measured rate < LOW_YIELD_MAX_RATE, or the operator's comma list
    (``NALU_FINAL_FIX_LOW_YIELD_KINDS``; ``none`` buys every kind again)."""
    raw = str((os.environ if env is None else env).get(LOW_YIELD_ENV) or "").strip()
    if raw.lower() in ("none", "off", "0", "-"):
        return frozenset()
    if raw:
        return frozenset(x.strip().upper() for x in raw.split(",") if x.strip())
    return frozenset(k for k, (fixed, tried) in REDO_FIX_RATE.items()
                     if tried >= 5 and fixed / tried < LOW_YIELD_MAX_RATE and k not in OWNER_KEPT)


def redo_family(f: dict[str, Any]) -> str:
    """The redo family of a paid finding: LINE_MISSING for a measured missing sentence, else its kind."""
    if f.get("kind") == "EXTRA_SPEECH" and "missing sentence" in str(f.get("text") or ""):
        return "LINE_MISSING"
    return str(f.get("kind") or "")


def _s6_codes(codes: Iterable[str] | None) -> set[str]:
    return {str(c).split(":", 1)[0].strip().lower() for c in codes or [] if str(c).strip()}


def redo_value(mapped: list[dict[str, Any]], *, prior: dict[str, Iterable[str]] | None = None,
               prompts: dict[str, str] | None = None, env: dict[str, str] | None = None,
               opens_on_start_frame: bool = False) -> list[dict[str, Any]]:
    """In place: each PAID finding a redo is not expected to fix becomes RECORD with ``redo_skipped`` (LOW_FIX_RATE,
    REPEAT_OF_S6_CORRECTION, IN_START_FRAME); then a unit whose remaining redo sentences are all already in its prompt
    (NO_PROMPT_DELTA).  ``prior``: unit -> its S6 redo-revision finding codes; ``prompts``: unit -> the prompt text it
    was last rendered with.  Returns the skipped rows (unit, kind, family, reason).  Pure."""
    low = low_yield_kinds(env)
    prior = prior or {}
    skipped: list[dict[str, Any]] = []

    def skip(f: dict[str, Any], reason: str, family: str) -> None:
        f["class"] = RECORD
        f["redo_skipped"] = reason
        skipped.append({"unit_id": f.get("unit_id"), "kind": f.get("kind"), "family": family, "reason": reason,
                        **({"owner_redo": f["owner_redo"]} if f.get("owner_redo") else {})})

    for f in mapped:
        if f.get("oily_deshine_handled") and f.get("unit_id"):
            # v13: recorded already (mark_owner_redo); listed so a unit redone anyway carries its sentence for free
            skipped.append({"unit_id": f.get("unit_id"), "kind": f.get("kind"), "family": redo_family(f),
                            "reason": DESHINE_HANDLED})
            continue
        if f.get("class") != PAID or not f.get("unit_id"):
            continue
        family = redo_family(f)
        if family in low:
            skip(f, LOW_YIELD, family)
        elif family not in OWNER_KEPT and _s6_codes(prior.get(str(f["unit_id"]))) & set(S6_CORRECTED.get(family, ())):
            skip(f, REPEAT_CORRECTION, family)
        elif opens_on_start_frame and f.get("at_unit_opening") and f["kind"] in ("FACE_DRIFT", "COSTUME_IDENTITY"):
            skip(f, IN_START_FRAME, family)
    for uid, text in (prompts or {}).items():
        rows = [f for f in mapped if f.get("class") == PAID and f.get("unit_id") == uid]
        kinds = {f["kind"] for f in rows}
        if not rows or kinds & _VARYING_SENTENCE or not text:
            continue
        sentences = [SENTENCES.get(k, "") for k in kinds]
        if all(s and s in text for s in sentences):
            for f in rows:
                skip(f, NO_PROMPT_DELTA, redo_family(f))
    return skipped


def ride_along_kinds(skipped: Iterable[dict[str, Any]], uid: str, kinds: Iterable[str]) -> list[str]:
    """The LOW_FIX_RATE kinds of ``uid`` whose sentence rides along with a redo the unit gets anyway (no extra
    credits): never a repeat of the unit's S6 correction, never a sentence already in its prompt."""
    have = set(kinds)
    out: list[str] = []
    for row in skipped:
        kind = str(row.get("kind") or "")
        if row.get("unit_id") == uid and row.get("reason") in (LOW_YIELD, DESHINE_HANDLED) and kind in SENTENCES \
                and kind not in have:
            have.add(kind)
            out.append(kind)
    return out


# ---------------------------------------------------------------------------------------------- free fixes
def free_settings(kinds: Iterable[str], environ: dict[str, str] | None = None) -> dict[str, Any]:
    """{env: {...}, kept_operator_env: [...]} for the FREE kinds: an env name the operator already set is kept."""
    env = os.environ if environ is None else environ
    out: dict[str, str] = {}
    kept = []
    for kind in sorted(set(kinds)):
        for name, value in FREE_SETTINGS.get(kind, {}).items():
            if str(env.get(name) or "").strip():
                kept.append(name)
            else:
                out[name] = value
    return {"env": out, "kept_operator_env": sorted(set(kept))}


def _invariants():
    try:
        from tools import s7_edit_invariants as inv  # noqa: PLC0415
    except ImportError:  # flat sys.path (engine tools dir)
        import s7_edit_invariants as inv  # type: ignore  # noqa: PLC0415
    return inv


def _free_spans(spans: list[tuple[float, float]], busy: list[tuple[float, float]], pad: float) -> list[tuple[float, float]]:
    """``spans`` minus every ``busy`` interval widened by ``pad`` (a neighbour's speech is never borrowed)."""
    out = []
    for lo, hi in spans:
        cur = [(float(lo), float(hi))]
        for b0, b1 in busy:
            nxt = []
            for a, b in cur:
                if b1 + pad <= a or b0 - pad >= b:
                    nxt.append((a, b))
                    continue
                if b0 - pad > a:
                    nxt.append((a, b0 - pad))
                if b1 + pad < b:
                    nxt.append((b1 + pad, b))
            cur = nxt
        out.extend(cur)
    return [(round(a, 3), round(b, 3)) for a, b in out if b - a > 0]


def static_shot_segments(uid: str, window: tuple[float, float], *, neighbours: list[dict[str, Any]],
                         speech: list[dict[str, Any]] | None = None, speaking: bool = False,
                         min_seconds: float | None = None) -> dict[str, Any]:
    """unit_recut segments splitting one over-long static unit, under the S7 edit invariants (tools/
    s7_edit_invariants; owner 2026-11-21, device 1101 E21: 1-2 s shots of a character who says nothing).

    ``window`` is the unit's source in/out in the current cut; ``speech`` the unit's ASR segments (source seconds,
    word timestamps when present); ``speaking`` the unit carries an on-screen scripted line.  ``neighbours`` are
    [{unit_id, unused: [(a, b), ...], speaking?, speech?}] (source seconds of that unit the cut does not show).

    * every cut sits at a line boundary (never inside a word, a line's tail kept) and every piece is >= the minimum
      shot (``min_seconds``, default s7_edit_invariants.min_shot_seconds());
    * CUTAWAY: only from a neighbour WITHOUT an on-screen line (a speaking neighbour's unused frames show a speaker
      who does not say what is heard), only from its frames with no speech in them, CUTAWAY_MIN_SECONDS..
      CUTAWAY_MAX_SECONDS long (a motivated reaction); the unit's own sound runs on under it;
    * PUNCH_IN otherwise: the second piece is a punch-in on the same take, split at a line boundary; for a speaking
      unit each piece carries part of the line (or is a >= 1.5 s reaction hold);
    * no such split -> status NO_LINE_BOUNDARY_SPLIT (nothing is cut).
    Returns {status, method, segments, cuts}; status TOO_SHORT_TO_SPLIT for cuts under STATIC_MIN_SPLIT_SECONDS."""
    inv = _invariants()
    a, b = float(window[0]), float(window[1])
    length = b - a
    if length < STATIC_MIN_SPLIT_SECONDS:
        return {"status": "TOO_SHORT_TO_SPLIT", "seconds": round(length, 3)}
    min_s = inv.min_shot_seconds() if min_seconds is None else float(min_seconds)
    reaction_s = max(inv.reaction_min_seconds(), min_s)
    words = inv.speech_words(speech)
    safe = inv.safe_intervals(words, a, b)

    def is_safe(t: float) -> bool:
        return any(lo - 1e-6 <= t <= hi + 1e-6 for lo, hi in safe)

    def piece_ok(x0: float, x1: float) -> bool:
        if x1 - x0 < min_s - 1e-6:
            return False
        return (not speaking or inv.speech_in(words, x0, x1) >= inv.SPEECH_OVERLAP_SECONDS
                or x1 - x0 >= reaction_s - 1e-6)

    for nb in neighbours or []:
        if nb.get("speaking"):
            continue
        busy = inv.spans(nb.get("speech"))
        for lo, hi in _free_spans([(float(x), float(y)) for x, y in nb.get("unused") or []], busy, inv.HEAD_LEAD_SECONDS):
            span = hi - lo
            c = round(min(CUTAWAY_MAX_SECONDS, span, length - 2 * min_s), 3)
            if c < CUTAWAY_MIN_SECONDS - 1e-6:
                continue
            centre = a + (length - c) / 2.0
            starts = []
            x = a + min_s
            while x + c <= b - min_s + 1e-6:
                m = round(x, 3)
                if is_safe(m) and is_safe(round(m + c, 3)) and piece_ok(a, m) and piece_ok(m + c, b):
                    starts.append(m)
                x += inv.STEP_SECONDS
            if not starts:
                continue
            m = min(starts, key=lambda v: (abs(v - centre), v))
            src = round(lo + (span - c) / 2, 3)
            return {"status": "PLANNED", "method": "CUTAWAY", "borrowed_from": nb["unit_id"], "cuts": [m, round(m + c, 3)],
                    "segments": [
                        {"video": [uid, round(a, 3), m], "audio": [uid, round(a, 3), m]},
                        {"video": [nb["unit_id"], src, round(src + c, 3)], "audio": [uid, m, round(m + c, 3)]},
                        {"video": [uid, round(m + c, 3), round(b, 3)], "audio": [uid, round(m + c, 3), round(b, 3)]}]}
    point = inv.split_points(words, a, b, min_s=min_s, speaking=speaking, reaction_s=reaction_s)
    if not point:
        return {"status": "NO_LINE_BOUNDARY_SPLIT", "seconds": round(length, 3)}
    m = round(point[0], 3)
    return {"status": "PLANNED", "method": "PUNCH_IN", "cuts": [m], "segments": [
        {"video": [uid, round(a, 3), m], "audio": [uid, round(a, 3), m]},
        {"video": [uid, m, round(b, 3)], "audio": [uid, m, round(b, 3)], "reframe": list(PUNCH_IN_FRAME)}]}


# ------------------------------------------------------------------------------------------- redo sentence
def _english(value: Any) -> str:
    text = " ".join(str(value or "").split()).strip().rstrip(".;,")
    return text if _ASCII_TEXT.match(text) else ""


def costume_sentence(rows: list[dict[str, Any]], character_ids: Iterable[str] | None = None) -> str:
    """The costume-colour pin for a COSTUME_IDENTITY redo, from the identity card's wardrobe rows
    (wardrobe bible: character / english name, primary_color, outer_layer).  Only plain English values are used
    (H3 prompt boundary); without any, the generic sentence."""
    wanted = {str(c) for c in (character_ids or []) if c}
    pins = []
    for row in rows or []:
        if wanted and str(row.get("character_id") or "") not in wanted and str(row.get("character") or "") not in wanted:
            continue
        name = next((_english(row.get(k)) for k in ("english_name", "name_en", "display_name_en", "character")
                     if _english(row.get(k))), "")
        colour = _english(row.get("primary_color"))
        garment = _english(row.get("outer_layer"))
        if name and colour:
            pins.append(f"{name} in {colour}{(' ' + garment) if garment else ''}")
    if not pins:
        return SENTENCES["COSTUME_IDENTITY"]
    return ("Each person wears exactly the costume colours of their identity reference image for the whole clip: "
            + "; ".join(pins[:4]) + "; no garment changes colour or style.")


def redo_sentence(kinds: list[str], *, wardrobe_rows: list[dict[str, Any]] | None = None,
                  character_ids: Iterable[str] | None = None, burn_retry: int = 0, prop_writing: str = "") -> str:
    """One line appended to the unit's provider prompt (the highest-priority kind's sentence, plus the costume pin
    when costume / identity is among the unit's findings).  ``burn_retry`` n > 0 swaps the burned-text sentence for
    the retry-indexed wording (BURN_RETRY_SENTENCES).  ``prop_writing``: the unit's prop meant to carry writing --
    the burned-text sentence is then the caption-only variant (PROP_WRITING_BURN_SENTENCES)."""
    kinds = sorted(set(kinds), key=lambda k: PAID_PRIORITY.get(k, 9))
    parts = []
    for kind in kinds:
        text = (costume_sentence(wardrobe_rows or [], character_ids) if kind == "COSTUME_IDENTITY"
                else burn_retry_sentence(burn_retry, prop_writing) if kind == "BURNED_TEXT"
                and (burn_retry > 0 or prop_writing)
                else SENTENCES.get(kind, ""))
        if text and text not in parts:
            parts.append(text)
    return " ".join(parts[:2])


def burn_retry_sentence(index: int, prop_writing: str = "") -> str:
    # plain words only (H3 voices digits / all-caps labels): "HOTEL 1898 note" -> "hotel note"
    prop = " ".join(re.sub(r"\d+", " ", str(prop_writing or "")).lower().split()).strip(" .,")
    if prop:
        # PROP_TEXT_NOT_CAPTION_DRIFT_V1 (El hombre de España E01 VU-003, 2026-12-15): "Nothing is written anywhere
        # ... no text of any kind" erased the handwriting a hotel note is meant to carry; a unit whose prop carries
        # writing gets the caption-only wording (still one distinct sentence per retry)
        template = PROP_WRITING_BURN_SENTENCES.get(max(0, index)) or \
            PROP_WRITING_BURN_SENTENCES[max(PROP_WRITING_BURN_SENTENCES)]
        return template.format(prop=prop)
    if index <= 0:
        return SENTENCES["BURNED_TEXT"]
    return BURN_RETRY_SENTENCES.get(index) or BURN_RETRY_SENTENCES[max(BURN_RETRY_SENTENCES)]


def prop_writing_name(cards: Iterable[dict[str, Any]] | None) -> str:
    """PROP_TEXT_NOT_CAPTION_DRIFT_V1: the English name of the first prop (reference card / prop row) whose
    description says it carries writing (written / printed / handwriting / letterhead / words / names), else ''."""
    for card in cards or []:
        if not isinstance(card, dict):
            continue
        words = " ".join(str(card.get(k) or "") for k in ("name", "description", "description_en", "what_en",
                                                           "name_en", "english_name"))
        if not _PROP_WRITING.search(words):
            continue
        name = next((str(card.get(k)) for k in ("english_name", "name_en", "display_name_en")
                     if str(card.get(k) or "").strip() and not re.search(r"[\u4e00-\u9fff]", str(card.get(k)))), "")
        if not name:
            desc = str(card.get("description_en") or card.get("what_en") or "")
            head = re.split(r"\s+(?:with|that|which|whose|on|in|of|has|is|bearing)\b|[,;.]", desc, maxsplit=1)[0]
            name = re.sub(r"^(?:a|an|the)\s+", "", head.strip(), flags=re.I)
        return name or "prop"
    return ""


def burn_retry_max(env: dict[str, str] | None = None) -> int:
    raw = str((os.environ if env is None else env).get(FIX_BURN_RETRY_ENV, FIX_BURN_RETRY_MAX)).strip()
    try:
        return max(0, min(FIX_BURN_RETRY_MAX, int(float(raw))))
    except ValueError:
        return FIX_BURN_RETRY_MAX


def plan_burn_retry(rec: dict[str, Any] | None, detection: dict[str, Any], *, retry_max: int,
                    budget_left: float | None, headroom: int | None, cost: int) -> dict[str, Any]:
    """What to do with a freshly landed fix-round redo take of a BURNED_TEXT unit.  Pure.

    ``rec`` is the unit's FINAL_FIX_REDO record ({"burn_retries": [...]}).  KEEP (clean / detector fail-open),
    RETRY n (still burned, retries left, the round's remaining budget AND the episode headroom cover one more
    take) or KEEP_BEST (the take with the fewest burned frames stays)."""
    done = len((rec or {}).get("burn_retries") or [])
    status = detection.get("status")
    if status == "FAIL_OPEN":
        return {"action": "KEEP", "reason": "DETECTOR_FAIL_OPEN", "retry": done}
    if status != "BURNED":
        return {"action": "KEEP", "reason": "RESOLVED" if done else "CLEAN", "retry": done}
    if retry_max <= 0:
        return {"action": "KEEP_BEST", "reason": "RETRY_DISABLED", "retry": done}
    if done >= retry_max:
        return {"action": "KEEP_BEST", "reason": "RETRY_MAX_REACHED", "retry": done}
    if budget_left is None or cost > budget_left:
        return {"action": "KEEP_BEST", "reason": "FINAL_FIX_BUDGET_CAP", "retry": done, "cost": cost,
                "budget_left": budget_left}
    if headroom is None:
        return {"action": "KEEP_BEST", "reason": "BUDGET_HEADROOM_UNKNOWN", "retry": done, "cost": cost}
    if cost > int(headroom):
        return {"action": "KEEP_BEST", "reason": "BUDGET_HEADROOM_SHORT", "retry": done, "cost": cost,
                "headroom": int(headroom)}
    return {"action": "RETRY", "reason": "BURNED_TEXT_STILL_DETECTED", "retry": done + 1, "cost": cost}


def burn_escalation_cap(env: dict[str, str] | None = None) -> int:
    """``NALU_FINAL_FIX_BURN_ESCALATION_CREDITS`` (default 15; 0 disables the escalation)."""
    raw = str((os.environ if env is None else env).get(BURN_ESCALATION_ENV, DEFAULT_BURN_ESCALATION_CREDITS)).strip()
    try:
        return max(0, int(float(raw)))
    except ValueError:
        return DEFAULT_BURN_ESCALATION_CREDITS


def burn_escalation_spent(redo_state: dict[str, Any] | None) -> float:
    """Credits the episode's burn escalations already planned (clean frame + video take, every unit)."""
    return round(sum(float((row.get("burn_escalation") or {}).get("planned_credits") or 0)
                     for row in ((redo_state or {}).get("units") or {}).values() if isinstance(row, dict)), 3)


def plan_burn_escalation(rec: dict[str, Any] | None, detection: dict[str, Any], *, cap: int, spent: float,
                         video_cost: int, image_cost: int, headroom: int | None) -> dict[str, Any]:
    """Whether a fix-round burned-text unit the retries left burned gets its ONE escalation take.  Pure.

    ESCALATE when the kept take is still BURNED, the unit had no escalation yet, the episode's escalation cap
    (:func:`burn_escalation_cap` minus :func:`burn_escalation_spent`) covers the clean frame + the video take, and
    the episode headroom covers it too; else SKIP with the reason (the best take is kept as before)."""
    rec = rec or {}
    cost = int(video_cost) + int(image_cost)
    if detection.get("status") != "BURNED":
        return {"action": "SKIP", "reason": "NOT_BURNED"}
    if rec.get("burn_escalation"):
        return {"action": "SKIP", "reason": "ALREADY_ESCALATED"}
    if cap <= 0:
        return {"action": "SKIP", "reason": "ESCALATION_DISABLED"}
    left = round(cap - float(spent or 0), 3)
    if cost > left:
        return {"action": "SKIP", "reason": "ESCALATION_CAP", "cost": cost, "cap": cap, "left": left}
    if headroom is None:
        return {"action": "SKIP", "reason": "BUDGET_HEADROOM_UNKNOWN", "cost": cost}
    if cost > int(headroom):
        return {"action": "SKIP", "reason": "BUDGET_HEADROOM_SHORT", "cost": cost, "headroom": int(headroom)}
    return {"action": "ESCALATE", "reason": "BURNED_AFTER_RETRIES", "retry": BURN_ESCALATION_RETRY, "cost": cost,
            "video_cost": int(video_cost), "image_cost": int(image_cost), "cap": cap, "left": left}


def confined_band(hits: list[dict[str, Any]] | None, band: tuple[float, float]) -> bool:
    """True when every burned hit with a position sits inside ``band`` (y fractions) -- the burn is our subtitle
    band's text only, nothing on the set.  Pure."""
    ys = [h.get("y_centre") for h in hits or [] if isinstance(h, dict)]
    ys = [float(y) for y in ys if isinstance(y, (int, float))]
    return bool(ys) and all(band[0] <= y <= band[1] for y in ys)


def round_budget_left(record: dict[str, Any] | None, redo_state: dict[str, Any] | None,
                      budget: int | None = None) -> float:
    """NALU_FINAL_FIX_BUDGET_CREDITS minus the round's planned redo spend minus every burn retry already
    submitted (all units share the one cap)."""
    paid = (record or {}).get("paid") or {}
    # v10: the round's money is its budget plus the owner reserve it was planned with
    cap = (budget_credits() + int(paid.get("owner_budget") or 0)) if budget is None else int(budget)
    planned = float(paid.get("planned_credits") or 0)
    retries = sum(float(r.get("cost") or 0) for row in ((redo_state or {}).get("units") or {}).values()
                  if isinstance(row, dict) for r in row.get("burn_retries") or [])
    return round(cap - planned - retries, 3)


# ------------------------------------------------------------------------------- voice / speaker gender
_FEMALE = {"female", "f", "woman", "girl", "女", "女性"}
_MALE = {"male", "m", "man", "boy", "男", "男性"}


def _sex(value: Any) -> str | None:
    v = str(value or "").strip().lower()
    return "female" if v in _FEMALE else "male" if v in _MALE else None


def voice_assignment_check(bindings: list[dict[str, Any]], registry_rows: list[dict[str, Any]],
                           character_entities: list[dict[str, Any]] | None = None) -> dict[str, Any]:
    """Is a speaker / voice gender mismatch a MAPPING bug in the unit's speaker_voice_contract?  Pure.

    For each binding: the speaking character (``character_id``) and the voice entity (``voice_entity_id``) are
    looked up in the voice registry (major_roles: entity_id, character_id, gender) and the character entities.
    MAPPING_BUG when the voice entity belongs to another character or its gender differs from the speaker's;
    CONTRACT_OK when every binding is consistent (the model voiced or lip-synced the wrong person: a generation
    defect, record + KB); UNKNOWN when genders / rows are missing."""
    by_entity = {str(r.get("entity_id")): r for r in registry_rows or [] if r.get("entity_id")}
    by_char = {str(r.get("character_id")): r for r in registry_rows or [] if r.get("character_id")}
    chars = {str(c.get("character_id")): c for c in character_entities or [] if c.get("character_id")}
    rows, bugs, unknown = [], [], []
    for b in bindings or []:
        cid, vid = str(b.get("character_id") or ""), str(b.get("voice_entity_id") or b.get("speaker_entity_id") or "")
        voice = by_entity.get(vid) or {}
        speaker = by_char.get(cid) or {}
        entity = chars.get(cid) or {}
        speaker_sex = _sex(speaker.get("character_gender") or speaker.get("gender") or entity.get("gender")
                           or entity.get("sex") or (entity.get("immutable") or {}).get("gender"))
        if not speaker_sex and entity:
            try:
                import voice_gender as _vg  # noqa: PLC0415
                speaker_sex = _vg.character_gender(entity)["gender"]
            except Exception:  # noqa: BLE001
                speaker_sex = None
        # the VOICE's gender: its recorded voice_gender (S4 rows since 2026-11-20; legacy rows: "gender"), else
        # voice_gender.py (system-voice table / voice name / reference F0)
        voice_sex = _sex(voice.get("voice_gender") or voice.get("gender"))
        if not voice_sex and voice:
            try:
                import voice_gender as _vg  # noqa: PLC0415 - same directory
                voice_sex = _vg.voice_gender(voice.get("voice_id") or voice.get("generation_voice_id"),
                                             voice_name=voice.get("voice_name"),
                                             f0=voice.get("reference_f0_hz"))["gender"]
            except Exception:  # noqa: BLE001
                voice_sex = None
        row = {"speaker": b.get("speaker"), "character_id": cid or None, "voice_entity_id": vid or None,
               "audio_slot": b.get("audio_slot"), "speaker_gender": speaker_sex, "voice_gender": voice_sex,
               "visible_speaker": b.get("visible_speaker")}
        owner = str(voice.get("character_id") or "")
        if owner and cid and owner != cid:
            row["problem"] = f"VOICE_ENTITY_OF_ANOTHER_CHARACTER:{owner}"
            bugs.append(row)
        elif speaker_sex and voice_sex and speaker_sex != voice_sex:
            row["problem"] = f"VOICE_GENDER_{voice_sex.upper()}_FOR_{speaker_sex.upper()}_SPEAKER"
            bugs.append(row)
        elif not speaker_sex or not voice_sex:
            unknown.append(row)
        rows.append(row)
    status = "MAPPING_BUG" if bugs else "NO_BINDINGS" if not rows else "UNKNOWN" if unknown else "CONTRACT_OK"
    return {"status": status, "bindings": rows, "bugs": bugs}


# ------------------------------------------------------------------------------------ tail-cut causes
CLIP_END_EPS = 0.05


def tail_cut_cause(row: dict[str, Any] | None, next_row: dict[str, Any] | None = None) -> dict[str, Any]:
    """Why a clipped line tail can survive the wider tail guard, from the unit's performance-cut row
    (tools/performance_cut: original_seconds, after_out, tail_guard {word_end, speech_end, guard, cut,
    capped_by_next_speech}) and the next unit's row.  Pure.

    CLIP_END_NO_ROOM      the guard reaches the clip's own end: the line runs to the last frame of the take, so no
                          S7 cut can extend it (hold-last-frame would freeze the picture, not finish the syllable)
    NEXT_SHOT_SPEECH_AT_HEAD  the next unit opens on speech within its first 0.15 s: the cut is a hard audio jump
    NEXT_SPEECH_IN_TAKE   unscripted speech right after the line in the same take (the guard still wins)
    GUARD_APPLIED         the guard was applied with room to spare: the report disagrees with the measurement
    NO_PERFORMANCE_CUT_ROW / NOT_A_MATCHED_LINE"""
    if not isinstance(row, dict):
        return {"cause": "NO_PERFORMANCE_CUT_ROW"}
    tg = row.get("tail_guard") or {}
    if not tg:
        return {"cause": "NOT_A_MATCHED_LINE", "status": row.get("status")}
    original = _num(row.get("original_seconds"))
    out = {k: tg.get(k) for k in ("word_end", "speech_end", "guard", "cut", "capped_by_next_speech")}
    out["original_seconds"] = original
    out["after_out"] = row.get("after_out")
    guard_at = _num(tg.get("guard")) or 0.0
    speech_end_at = _num(tg.get("speech_end"))
    if original is not None and (guard_at >= original - CLIP_END_EPS
                                 or (speech_end_at is None and (_num(row.get("after_out")) or 0) >= original - CLIP_END_EPS)):
        return {**out, "cause": "CLIP_END_NO_ROOM"}
    nxt = next_row if isinstance(next_row, dict) else {}
    head = _num(nxt.get("line_start_seconds"))
    nin = _num(nxt.get("after_in")) or 0.0
    if head is not None and head - nin <= 0.15:
        return {**out, "cause": "NEXT_SHOT_SPEECH_AT_HEAD", "next_unit": nxt.get("unit_id"),
                "next_line_lead_seconds": round(head - nin, 3)}
    if tg.get("capped_by_next_speech"):
        return {**out, "cause": "NEXT_SPEECH_IN_TAKE"}
    return {**out, "cause": "GUARD_APPLIED"}


def apply_sentence(text: str, sentence: str) -> str:
    """``text`` with the redo sentence as its last line (trailing newlines kept); unchanged when empty / present."""
    if not sentence or sentence in text:
        return text
    core = text.rstrip("\n")
    return core + "\n" + sentence + text[len(core):]


def strip_sentence(text: str, sentence: str) -> tuple[str, bool]:
    """The exact inverse of :func:`apply_sentence`."""
    marker = "\n" + str(sentence or "")
    if sentence and marker in text:
        return text.replace(marker, "", 1), True
    return text, False


def task_sentence(payload: dict[str, Any] | None) -> str:
    value = (payload or {}).get(TASK_FIELD)
    return str(value.get("sentence") or "") if isinstance(value, dict) else ""


# --------------------------------------------------------------------------------------------- the record
def summary(record: dict[str, Any] | None) -> dict[str, Any]:
    """The concise view (S8 details, checkpoint, fleet status)."""
    record = record if isinstance(record, dict) else {}
    paid = record.get("paid") or {}
    rec = record.get("reconciliation") or {}
    out = {"status": record.get("status"),
           "first_verdict": (record.get("first_review") or {}).get("verdict"),
           "second_verdict": (record.get("second_review") or {}).get("verdict"),
           "findings": len(record.get("findings") or []),
           "free_fixes": sorted({a.get("kind") for a in record.get("free_actions") or [] if a.get("kind")}),
           "units_redone": [r.get("unit_id") for r in paid.get("selected") or []],
           "planned_credits": paid.get("planned_credits", 0),
           "credits_spent": record.get("credits_spent"),
           "unresolved": len(record.get("unresolved") or [])}
    if rec:
        out["reconciliation"] = dict(rec.get("counts") or {})
        out["second_findings"] = rec.get("second_findings")
    owner = sorted({str(r.get("unit_id")) for r in paid.get("selected") or [] if r.get("owner_redo")})
    if owner:
        out["owner_redone"] = owner
    unfunded = sorted({str(r.get("unit_id")) for r in paid.get("skipped") or []
                       if r.get("reason") == OWNER_REDO_UNFUNDED and r.get("unit_id")})
    if unfunded:
        out["owner_redo_unfunded"] = unfunded
    not_bought = [r for r in list(paid.get("skipped") or []) + list((record.get("redo_value") or {}).get("skipped") or [])
                  if r.get("reason") in (LOW_YIELD, REPEAT_CORRECTION, NO_PROMPT_DELTA)]
    if not_bought:  # FINAL_FIX_REDO_VALUE_V1: recorded, not re-rolled
        out["redo_not_bought"] = sorted({f"{str(r.get('unit_id')).rsplit('-', 1)[-1]}:{r.get('family') or r.get('kind')}"
                                         f":{r.get('reason')}" for r in not_bought})
    burn = paid.get("burn_checks") or {}
    if burn:
        out["burn_redo"] = {uid: row.get("status") for uid, row in burn.items()}
        esc = {uid: row["escalation"] for uid, row in burn.items() if row.get("escalation")}
        if esc:
            out["burn_escalation"] = esc
    bugs = [f.get("unit_id") for f in [*(record.get("findings") or []),
                                       *((record.get("second_review") or {}).get("findings") or [])]
            if (f.get("voice_check") or {}).get("status") == "MAPPING_BUG"]
    if bugs:
        out["voice_mapping_bugs"] = sorted({u for u in bugs if u})
    out.update(objective_summary(record))
    return out


def status_note(record: dict[str, Any] | None) -> str:
    """One line for the fleet status note, '' when there is nothing to report: the round, then the plan parity and
    the objective defects left at release (2026-11-23)."""
    return "; ".join(x for x in (_round_note(record), objective_note(record)) if x)


def _round_note(record: dict[str, Any] | None) -> str:
    s = summary(record)
    if not s["status"] or s["status"] in ("DISABLED",):
        return ""
    if s["status"] == "NOT_NEEDED":
        return "final-fix: not needed (review clean)"
    parts = [f"final-fix {s['status']}", f"1st {s['first_verdict'] or '?'} ({s['findings']})"]
    if s["second_verdict"]:
        parts.append(f"2nd {s['second_verdict']}"
                     + (f" ({s['second_findings']})" if s.get("second_findings") is not None else ""))
    if s["free_fixes"]:
        parts.append("free " + ",".join(s["free_fixes"]))
    if s["units_redone"]:
        parts.append(f"redo {','.join(s['units_redone'])} ({s['planned_credits']} cr)")
    if s.get("owner_redo_unfunded"):
        parts.append("OWNER REDO UNFUNDED " + ",".join(s["owner_redo_unfunded"]))
    if s.get("redo_not_bought"):
        parts.append("recorded, no re-roll " + ",".join(s["redo_not_bought"]))
    if s.get("burn_redo"):
        parts.append("burn " + ",".join(f"{u.rsplit('-', 1)[-1]}={v}" for u, v in s["burn_redo"].items()))
    if s.get("burn_escalation"):
        parts.append("burn-esc " + ",".join(f"{u.rsplit('-', 1)[-1]}={v}" for u, v in s["burn_escalation"].items()))
    counts = s.get("reconciliation") or {}
    if counts:
        parts.append(f"resolved {counts.get(RESOLVED, 0)} persists {counts.get(PERSISTS, 0)} "
                     f"new {counts.get(NEW, 0)} unverified {counts.get(UNVERIFIED, 0)}")
    if s["unresolved"]:
        parts.append(f"unresolved {s['unresolved']}")
    if s.get("voice_mapping_bugs"):
        parts.append("VOICE MAPPING BUG " + ",".join(s["voice_mapping_bugs"]))
    return "; ".join(parts)


def unresolved(record: dict[str, Any] | None) -> list[dict[str, Any]]:
    """Distinct findings left after the round.  With a second review reconciled: PERSISTS + NEW.  Without one
    (no actionable fix / disabled / second review not of a new cut): record-only and not-redone paid findings, and
    -- when a second verdict exists but could not be reconciled -- everything acted on, UNVERIFIED_AFTER_FIX."""
    record = record if isinstance(record, dict) else {}
    rec = record.get("reconciliation")
    if isinstance(rec, dict) and rec.get("second_findings") is not None:
        rows = [r for r in rec.get("rows") or [] if r.get("status") == PERSISTS] + list(rec.get("new") or [])
        return [{**{k: r.get(k) for k in ("kind", "class", "unit_id", "window", "source", "severity")
                    if r.get(k) is not None}, "state": r["status"]} for r in rows]
    redone = {r.get("unit_id") for r in (record.get("paid") or {}).get("selected") or []}
    second = (record.get("second_review") or {}).get("verdict")
    out = []
    for f in record.get("findings") or []:
        base = {k: f.get(k) for k in ("kind", "class", "unit_id", "window", "source") if f.get(k) is not None}
        if f.get("class") == RECORD:
            out.append({**base, "state": "RECORD_ONLY"})
        elif f.get("class") == PAID and f.get("unit_id") not in redone:
            out.append({**base, "state": "PAID_REDO_NOT_DONE"})
        elif second and second != "PASS":
            out.append({**base, "state": "UNVERIFIED_AFTER_FIX"})
    return out


def checkpoint_lines(record: dict[str, Any] | None) -> list[str]:
    if not isinstance(record, dict) or not record.get("status"):
        return []
    s = summary(record)
    lines = ["## Final fix round (owner policy 2026-11-20: never wait on quality)", "",
             f"* status **{s['status']}** — first review {s['first_verdict'] or '—'} ({s['findings']} distinct "
             f"findings), second review {s['second_verdict'] or '—'}",
             f"* free S7 fixes: {', '.join(s['free_fixes']) or 'none'}",
             f"* paid S6 redo: {', '.join(s['units_redone']) or 'none'} (planned {s['planned_credits']} credits, "
             f"cap {(record.get('paid') or {}).get('budget_cap', '—')})"]
    for row in (record.get("paid") or {}).get("skipped") or []:
        lines.append(f"  * not redone `{row.get('unit_id') or '—'}` {row.get('kind')}: {row.get('reason')}")
    for uid, row in ((record.get("paid") or {}).get("burn_checks") or {}).items():
        lines.append(f"  * burned-text redo `{uid}`: {row.get('status')} after {row.get('retries', 0)} retr"
                     f"{'y' if row.get('retries') == 1 else 'ies'} (kept take burned frames "
                     f"{row.get('kept_burned_frames', '—')})")
    counts = s.get("reconciliation") or {}
    if counts:
        lines.append(f"* after the round: resolved {counts.get(RESOLVED, 0)}, persists {counts.get(PERSISTS, 0)}, "
                     f"new {counts.get(NEW, 0)}, unverified {counts.get(UNVERIFIED, 0)}")
    rest = record.get("unresolved") or unresolved(record)
    if rest:
        lines.append(f"* unresolved findings ({len(rest)}): " + ", ".join(
            f"{r.get('kind')}{('@' + r['unit_id']) if r.get('unit_id') else ''} [{r.get('state')}]" for r in rest[:12]))
    if s.get("voice_mapping_bugs"):
        lines.append(f"* speaker / voice MAPPING BUG in the voice contract: {', '.join(s['voice_mapping_bugs'])}")
    lines += objective_lines(record)
    lines.append("")
    return lines


# ---------------------------------------------------------------------- plan parity + objective defects (v6)
def plan_parity_findings(parity: Any) -> list[dict[str, Any]]:
    """Pass D's per-unit plan parity (gemini_review_passes.plan_parity_record) as findings of the round: a NO unit
    is PLAN_MISMATCH of that unit (paid redo with the plan sentence), at its window, with its severity; a P0 NO is
    a trigger of the round on its own (2026-11-23, E24: role reversed, wrong location, invented people, missing
    beats -- and nothing triggered).  A planned unit not in the cut is recorded (PLAN_UNIT_NOT_IN_CUT)."""
    out: list[dict[str, Any]] = []
    for row in (parity.get("units") or []) if isinstance(parity, dict) else []:
        if not isinstance(row, dict) or not row.get("unit_id"):
            continue
        decision = row.get("delivered")
        if decision == "NO":
            sev = severity_of(row.get("severity") or "P1")
            a, b = _num(row.get("start")), _num(row.get("end"))
            out.append({"source": PLAN_SOURCE, "item": "QA-PLAN-MISMATCH", "kind_hint": "PLAN_MISMATCH",
                        "unit_id": str(row["unit_id"]), "severity": sev, **({"trigger": True} if sev == "P0" else {}),
                        **({"window": [round(a, 3), round(b if b is not None else a, 3)]} if a is not None else {}),
                        "reasons": list(row.get("reasons") or []),
                        "text": f"plan parity NO ({', '.join(row.get('reasons') or []) or 'not delivered'}): "
                                f"{row.get('seen') or ''} {row.get('why') or ''}".strip()[:240]})
        elif decision == "NOT_IN_CUT":
            out.append({"source": PLAN_SOURCE, "item": "QA-PLAN-MISMATCH", "kind_hint": PLAN_NOT_IN_CUT,
                        "unit_id": str(row["unit_id"]), "severity": "P2",
                        "text": "planned unit is not in the release timeline (its beat is missing from the cut)"})
    return out


def plan_parity_summary(parity: Any) -> dict[str, Any]:
    """The concise per-unit parity for the record, the episode record and the fleet note."""
    if not isinstance(parity, dict) or not parity.get("units"):
        return {}
    keep = ("unit_id", "start", "end", "delivered", "reasons", "severity", "seen")
    return {"status": parity.get("status"), "delivered": parity.get("delivered"), "total": parity.get("total"),
            "counts": dict(parity.get("counts") or {}), "note": parity.get("note"),
            "no_units": [r.get("unit_id") for r in parity["units"] if r.get("delivered") == "NO"],
            "p0_no_units": [r.get("unit_id") for r in parity["units"]
                            if r.get("delivered") == "NO" and severity_of(r.get("severity") or "P1") == "P0"],
            "units": [{k: r.get(k) for k in keep if r.get(k) not in (None, [], "")} for r in parity["units"]],
            **({"stale": parity["stale"]} if parity.get("stale") else {})}


RELEASE_POLICY_ENV = "NALU_RELEASE_BLOCK_OBJECTIVE_DEFECTS"
RELEASE_CLASSES_ENV = "NALU_RELEASE_BLOCK_CLASSES"
#: owner decision 2026-11-23 (option iii): the release is HELD only for these objective defects; every other one is
#: recorded.  A hold never stalls the line: the episode is finished as usual (S7 / S8), not sent to X2C, recorded as
#: RELEASE_HELD:<classes> and queued as a redo candidate; production moves on to the next episode.
RELEASE_BLOCK_OBJECTIVE_DEFECTS = True
RELEASE_BLOCK_CLASSES = frozenset({"RUNTIME_SHORT", "BURN_UNRESOLVED"})
OBJECTIVE_CLASSES = ("RUNTIME_SHORT", "BURN_UNRESOLVED", "STRAY_VOICES", "PLAN_NO_UNITS", "SILENT_MOUTH")
RELEASE_HELD = "RELEASE_HELD"
#: a cut shorter than this share of the brief's target runtime is an objective defect (E24: 56 s of 110 s)
RUNTIME_MIN_RATIO = 0.85
_BURN_KINDS = ("BURNED_TEXT", "REFERENCE_SHEET_LEAK")
#: a burn the S7 burned-text handling accepted (the burned line IS the correct cue) does not hold the release
BURN_ACCEPTED = "ACCEPT_CORRECT"
#: owner 2026-11-30 (rule A): a verbatim PART of the unit's own line in / near our band -- not held, our cue kept
BURN_ACCEPTED_PARTIAL = "ACCEPT_PARTIAL"
#: SCENE_CHUNK option A (owner 2026-12-01): our subtitles are off for a chunk whose dialogue H3 burned correctly
CHUNK_CAPTIONS_OFF = "SCENE_CHUNK_CAPTIONS_OFF"


def release_block_objective_defects(env: dict[str, str] | None = None) -> bool:
    raw = str((os.environ if env is None else env).get(RELEASE_POLICY_ENV) or "").strip().lower()
    if raw in ("1", "on", "true", "yes"):
        return True
    if raw in ("0", "off", "false", "no"):
        return False
    return RELEASE_BLOCK_OBJECTIVE_DEFECTS


def release_block_classes(env: dict[str, str] | None = None) -> frozenset[str]:
    """The classes that hold the release: RELEASE_BLOCK_CLASSES, or ``NALU_RELEASE_BLOCK_CLASSES`` (comma list of
    OBJECTIVE_CLASSES, ``all`` or ``none``) to narrow or widen it."""
    raw = str((os.environ if env is None else env).get(RELEASE_CLASSES_ENV) or "").strip()
    if not raw:
        return RELEASE_BLOCK_CLASSES
    if raw.lower() == "all":
        return frozenset(OBJECTIVE_CLASSES)
    if raw.lower() == "none":
        return frozenset()
    return frozenset(c.strip().upper() for c in raw.split(",") if c.strip().upper() in OBJECTIVE_CLASSES)


def _suspect_decision(row: dict[str, Any]) -> str:
    """The reviewer's decision on a local suspect when it gave one, else Gemini's (checklist or Gemini record)."""
    return str(row.get("reviewer") or row.get("decision") or row.get("gemini") or "NOT_ANSWERED").upper()


def burn_acceptance(row: dict[str, Any] | None) -> str:
    """How a burn the S7 strict burned-line check decided is accepted: ACCEPT_CORRECT (#303, owner 2026-11-23: the
    burned line IS the cue's line, our copy suppressed), ACCEPT_PARTIAL (owner 2026-11-30, rule A: the burned text is
    a verbatim PART of the unit's line, our full cue kept), or '' (not accepted).  The row's ``strict_burn_verdicts``
    (S6 rows / their findings, from ``burned_line_checks`` of <EP>_BURNIN_SUBTITLES.json) must hold no REJECT_*;
    any ACCEPT_PARTIAL makes it partial, else ACCEPT_CORRECT accepts.  Or a single ``burn_verdict``/``verdict``/...
    field (a ``burned_line_checks`` row) says so.  ``duplicate_suppressed`` counts only with an accepting strict
    verdict; the S6 finding's "our copy was suppressed in S7" text is the legacy marker of ACCEPT_CORRECT."""
    row = row if isinstance(row, dict) else {}
    if str(row.get("accepted") or "").upper() == CHUNK_CAPTIONS_OFF:
        return CHUNK_CAPTIONS_OFF
    verdicts = [str(v).upper() for v in row.get("strict_burn_verdicts") or []]
    if verdicts:
        if any(v.startswith("REJECT") for v in verdicts):
            return ""
        return (BURN_ACCEPTED_PARTIAL if BURN_ACCEPTED_PARTIAL in verdicts
                else BURN_ACCEPTED if BURN_ACCEPTED in verdicts else "")
    fields = [str(row.get(k) or "").upper() for k in ("burn_verdict", "verdict", "decision", "status", "state",
                                                      "resolution")]
    if any(v.startswith("REJECT") for v in fields):
        return ""
    if BURN_ACCEPTED_PARTIAL in fields:
        return BURN_ACCEPTED_PARTIAL
    if BURN_ACCEPTED in fields or row.get("accept_correct"):
        return BURN_ACCEPTED
    return BURN_ACCEPTED if "our copy was suppressed in S7" in str(row.get("text") or "") else ""


def burn_accepted(row: dict[str, Any] | None) -> bool:
    """A burn the S7 strict burned-line check accepted (ACCEPT_CORRECT or ACCEPT_PARTIAL, :func:`burn_acceptance`)."""
    return bool(burn_acceptance(row))


# ---------------------------------------------------------------- rule B: writing on a PROP is not burned text
#: owner 2026-11-30 (0899 E20 VU-024: garbled characters on the book the heroine holds held the release): writing
#: that belongs to a prop in the scene -- a book cover / pages, a plaque / sign, a letter, a scroll, a label on an
#: object: text on an object's surface that moves with it, not a screen-aligned caption -- does NOT count as burned
#: text for the release hold, even garbled.  Decided deterministically where the S6 / final-fix detection hits allow
#: (:func:`hits_text_class`) and / or by the final review's classification (``text_class`` of a burned-text suspect
#: or finding, else its wording, :func:`reviewer_text_class`); when unsure it stays burned.
PROP_TEXT = "PROP_TEXT"
CAPTION_TEXT = "CAPTION"
OVERLAY_TEXT = "OVERLAY"
TEXT_CLASSES = (PROP_TEXT, CAPTION_TEXT, OVERLAY_TEXT)
#: a reviewer's words that put the text on a prop (Gemini / Codex write Chinese; a few English forms)
PROP_WORDS = re.compile(
    r"道具|书页|书上|书本|书封|书皮|封面|册子|卷册|户籍|账本|账册|簿|牌匾|匾额|招牌|告示|榜文|布告|信纸|信封|信上|书信|卷轴|"
    r"标签|对联|碑|印章|令牌|腰牌|\bprops?\b|\bbook\b|\bplaque\b|\bsignboard\b|\bscroll\b|\benvelope\b|"
    r"\blabel on\b", re.I)
#: words that make it a caption whatever else is said (a burned dialogue line, a second subtitle row, stacking)
CAPTION_WORDS = re.compile(r"台词|第二行|两行|压在|叠在|字幕下|字幕上方|stack|second (?:subtitle|caption)|"
                           r"dialogue line", re.I)
#: a whole-frame hit smaller than a caption glyph (the band pass's own floor, 40 px at 720 w) or off the centre line
CAPTION_MIN_GLYPH_PX = 40.0
CAPTION_MAX_X_OFFSET = 0.12
#: CAPTION_LIKE_BURN_V1 (h3_burn_retry.CAPTION_STRONG_SCORE): a band-pass read below this is not a caption by itself
CAPTION_STRONG_SCORE = 0.7


#: PROP_TEXT_NOT_CAPTION_DRIFT_V1: a prop description that says the prop carries writing
_PROP_WRITING = re.compile(
    r"手写|写着|写有|写下|写上|落笔|字迹|笔迹|印刷|印着|印有|抬头|签名|署名|名字|姓名|字样|文字|题字|刻字|"
    r"\b(?:written|writing|handwrit\w*|printed|letterhead|lettering|inscri\w*|signature|words|names?)\b", re.I)


def reviewer_text_class(row: dict[str, Any] | None) -> str:
    """PROP_TEXT / CAPTION / OVERLAY when a reviewer classified a burned-text item (its ``text_class`` field, or the
    suspect it answers), else PROP_TEXT when its words put the text on a prop and nothing makes it a caption, else ''
    (unknown).  Pure."""
    row = row if isinstance(row, dict) else {}
    for key in ("text_class",):
        value = str(row.get(key) or (row.get("suspect") or {}).get(key) or "").strip().upper()
        if value in TEXT_CLASSES:
            return value
    words = " ".join(str(row.get(k) or "") for k in ("reason", "text", "evidence", "description"))
    if CAPTION_WORDS.search(words):
        return ""
    return PROP_TEXT if PROP_WORDS.search(words) else ""


def hits_text_class(hits: list[dict[str, Any]] | None, *, declared_prop: bool = False) -> str:
    """The deterministic class of a kept take's burned-text detection hits (h3_burn_retry.detect): CAPTION when any
    hit is the band caption pass (screen-aligned, centred, caption-sized) or says the unit's line (LINE_MATCH);
    PROP_TEXT when every hit is a whole-frame read that is not screen-aligned (vertical, smaller than a caption glyph
    or off the centre line) and the text is vertical or the unit declares a text-bearing prop; '' otherwise
    (unknown -- the reviewer decides, and unsure stays burned).  Pure."""
    rows = [h for h in hits or [] if isinstance(h, dict)]
    if not rows:
        return ""
    ys = [_num(h.get("y_centre")) for h in rows]
    if all(y is not None and not (0.55 <= y <= 0.95) for y in ys):
        return OUTSIDE_BAND_TEXT  # owner 2026-11-30 / 2026-12-06: outside our subtitle band = not a caption burn
    # CAPTION_LIKE_BURN_V1 (owner 2026-12-08): the detector tags each hit it kept as a caption (STRONG / WEAK);
    # older records: a band-pass hit is a caption only when read confidently (焚骨宴 E07 ledger text read 0.6 in the
    # band and held as CAPTION) -- a shaky band read is left to the reviewer
    if any("caption" in h for h in rows):
        if any(h.get("caption") in ("STRONG", "WEAK") for h in rows):
            return CAPTION_TEXT
        return PROP_TEXT
    for h in rows:
        if str(h.get("kind") or "").upper() == "LINE_MATCH" or \
                (h.get("pass") != "WHOLE_FRAME" and float(_num(h.get("score")) or 1.0) >= CAPTION_STRONG_SCORE):
            return CAPTION_TEXT

    def off_axis(h: dict[str, Any]) -> bool:
        glyph, x = _num(h.get("glyph_px_at_720")), _num(h.get("x_centre"))
        return bool(h.get("vertical")) or (glyph is not None and glyph < CAPTION_MIN_GLYPH_PX) or \
            (x is not None and abs(x - 0.5) > CAPTION_MAX_X_OFFSET)

    if all(off_axis(h) for h in rows) and (declared_prop or all(h.get("vertical") for h in rows)):
        return PROP_TEXT
    return ""


def prop_text_decision(det_class: str, reviewer_classes: Iterable[str]) -> bool:
    """Rule B: the burn is a prop's writing.  A deterministic CAPTION always holds; a deterministic PROP_TEXT holds
    unless a reviewer explicitly called it a caption / overlay; unknown geometry follows the reviewer's PROP_TEXT
    (only when no reviewer called it otherwise)."""
    classes = [c for c in reviewer_classes if c]
    if det_class == OUTSIDE_BAND_TEXT:
        return True
    if det_class == CAPTION_TEXT:
        return False
    if any(c in (CAPTION_TEXT, OVERLAY_TEXT) for c in classes):
        return False
    return det_class == PROP_TEXT or PROP_TEXT in classes


def _suspect_parts(text: Any) -> list[str]:
    return [t.strip() for t in str(text or "").split(" / ") if t.strip()]


def _burn_source(record: dict[str, Any], row: dict[str, Any]) -> dict[str, Any] | None:
    """The finding an unresolved burn row came from (same kind and unit, or a window within DEDUPE_S)."""
    pool = [*(record.get("findings") or []), *((record.get("second_review") or {}).get("findings") or [])]
    for f in pool:
        if f.get("kind") != row.get("kind"):
            continue
        if (row.get("unit_id") and f.get("unit_id") == row.get("unit_id")) or \
                (row.get("window") and f.get("window") and _near(row["window"], f["window"], DEDUPE_S)):
            return f
    return None


def objective_defects(record: dict[str, Any] | None, *, runtime_s: float | None = None,
                      target_s: float | None = None, plan_parity: dict[str, Any] | None = None,
                      suspect_checks: list[dict[str, Any]] | None = None,
                      text_removed: Any = None,
                      burn_verdicts: dict[str, list[str]] | None = None,
                      segments: list[dict[str, Any]] | None = None,
                      unit_lines: dict[str, list[str]] | None = None,
                      burn_evidence: dict[str, dict[str, Any]] | None = None,
                      captions_off: Any = None,
                      caption_measure: dict[str, Any] | None = None) -> dict[str, Any]:
    """The objective (measured, not opinion) defects left at release:

    runtime           the cut's content runtime vs the brief's target (short below RUNTIME_MIN_RATIO)
    unresolved_burns  burned text / sheet leak findings the round left unresolved, plus local OCR text runs that
                      neither Gemini nor the reviewer dismissed (not within 1 s of one already listed); ``blocking``:
                      not ACCEPT_CORRECT (:func:`burn_accepted`) and, for an OCR run, CONFIRMED by a reviewer
    stray_voices      ASR speech in planned-silent units nobody dismissed
    silent_mouths     S7-muted model voices in units with no line whose moving lips a reviewer CONFIRMED (2026-11-24)
    plan_no_units     units pass D judged NOT delivered (plan_not_in_cut: planned units missing from the cut,
                      listed, not counted)
    ``count`` sums them; ``classes`` names those present; ``blocking_classes`` those that may hold the release
    (RUNTIME_SHORT when short, BURN_UNRESOLVED when a blocking burn is left -- the policy decides).
    ``text_removed``: units whose picture in this cut is the S7 local burned-text removal's cleaned copy
    (tools/burned_text_removal.py, 2026-11-23) -- their round-unresolved burn is listed, never blocking.
    ``burn_verdicts``: unit -> the S7 strict burned-line verdicts (``burned_line_checks``) of units whose KEPT
    final-fix take burns only inside our subtitle band (v7): all ACCEPT_CORRECT = the burned line is exactly our
    line, steady, and S7 drew no second copy -- listed, not blocking (the same rule as an S6 unresolved burn).

    Owner 2026-11-30 (0899 E20): rule A -- a burn whose text is a verbatim contiguous PART of the unit's own line
    (ACCEPT_PARTIAL: the strict check / its stored segments, or a local OCR run in our subtitle band whose rows are
    parts of the unit's lines -- ``unit_lines`` by unit, the unit from ``segments``, the release timeline) is listed,
    not blocking, ``accepted`` ACCEPT_PARTIAL; rule B -- writing on a PROP (``burn_evidence`` {unit: {hits,
    declared_prop}} for the deterministic class, the reviewers' ``text_class`` / wording) is listed, not blocking,
    ``accepted`` PROP_TEXT.  ``accepted_cosmetic`` lists both (the final-fix record's accepted cosmetic defects)."""
    import subtitle_text_match as _stm  # noqa: PLC0415 -- same directory
    record = record if isinstance(record, dict) else {}
    runtime: dict[str, Any] = {}
    if _num(runtime_s) is not None and _num(target_s):
        ratio = round(float(runtime_s) / float(target_s), 3)
        runtime = {"runtime_seconds": round(float(runtime_s), 2), "target_seconds": round(float(target_s), 2),
                   "ratio": ratio, "min_ratio": RUNTIME_MIN_RATIO, "short": ratio < RUNTIME_MIN_RATIO}
    lines_of = {str(k): [str(x) for x in v or []] for k, v in (unit_lines or {}).items()}
    evidence = burn_evidence or {}

    def unit_of(window: Any, uid: Any = None) -> str:
        if uid:
            return str(uid)
        seg = unit_at(segments or [], window) if window else None
        return str((seg or {}).get("unit_id") or "")

    def parts_partial(text: Any, uid: str) -> bool:
        parts = _suspect_parts(text)
        return bool(parts) and bool(lines_of.get(uid)) and all(
            _stm.partial_line_piece(t, lines_of[uid]) is not None for t in parts)

    # the reviewers' classifications of burned text per unit (rule B), and the units whose burn rule A accepts
    live_checks = [row for row in suspect_checks or [] if (row.get("suspect") or {}).get("kind") == "burned_text"]
    reviewer: dict[str, list[str]] = {}
    for row in live_checks:
        sus = row.get("suspect") or {}
        uid = unit_of(sus.get("window"), sus.get("unit"))
        if not uid:
            continue
        cls = reviewer_text_class(row) or reviewer_text_class(sus)
        if not cls and _suspect_decision(row) == "CONFIRMED":
            cls = "CONFIRMED_UNCLASSIFIED"  # a confirmed burn nobody put on a prop: the unit is not "all prop"
        reviewer.setdefault(uid, []).append(cls)
    partial_units = set()
    for uid, verdicts in (burn_verdicts or {}).items():
        if burn_acceptance({"strict_burn_verdicts": verdicts}) == BURN_ACCEPTED_PARTIAL:
            partial_units.add(str(uid))
    for row in live_checks:
        sus = row.get("suspect") or {}
        uid = unit_of(sus.get("window"), sus.get("unit"))
        if _suspect_decision(row) != "DISMISSED" and sus.get("where") == "字幕带" and parts_partial(sus.get("text"), uid):
            partial_units.add(uid)
    # owner 2026-12-02 (0899 E23, LINE_UNIT): "correct burned subtitles -> don't add ours" per unit -- a unit whose
    # every burned-text run the local OCR read (anywhere in the picture, whatever a reviewer decided) is a verbatim
    # part of its own lines, and whose strict verdicts hold no REJECT, burned only its correct dialogue: its burn is
    # accepted (ACCEPT_PARTIAL) like rule A.  One garbled / wrong / foreign run keeps the unit's old rule.
    runs: dict[str, list[bool]] = {}
    for row in live_checks:
        sus = row.get("suspect") or {}
        uid = unit_of(sus.get("window"), sus.get("unit"))
        if uid:
            runs.setdefault(uid, []).append(parts_partial(sus.get("text"), uid))
    for uid, ok in runs.items():
        verdicts = [str(v).upper() for v in (burn_verdicts or {}).get(uid) or []]
        if ok and all(ok) and not any(v.startswith("REJECT") for v in verdicts):
            partial_units.add(uid)

    def prop_of(uid: str, *rows: dict[str, Any] | None) -> bool:
        ev = evidence.get(uid) or {}
        det = hits_text_class(ev.get("hits"), declared_prop=bool(ev.get("declared_prop")))
        classes = [reviewer_text_class(r) for r in rows if r] + [c for c in reviewer.get(uid, [])]
        if "CONFIRMED_UNCLASSIFIED" in classes and det != PROP_TEXT:
            return False
        return prop_text_decision(det, [c for c in classes if c != "CONFIRMED_UNCLASSIFIED"])

    burns = []
    for r in (record.get("unresolved") or unresolved(record)):
        if r.get("kind") not in _BURN_KINDS:
            continue
        src = _burn_source(record, r)
        uid = str(r.get("unit_id") or "")
        how = burn_acceptance(r) or burn_acceptance(src)
        unit_verdicts = (burn_verdicts or {}).get(uid)
        if not how and unit_verdicts and r.get("kind") == "BURNED_TEXT":
            how = burn_acceptance({"strict_burn_verdicts": unit_verdicts})
        if not how and r.get("kind") == "BURNED_TEXT" and uid in partial_units:
            how = BURN_ACCEPTED_PARTIAL
        if not how and r.get("kind") == "BURNED_TEXT" and (not_a_caption_burn(r) or not_a_caption_burn(src)):
            how = OUTSIDE_BAND_TEXT if (r.get("outside_subtitle_band") or (src or {}).get("outside_subtitle_band")) \
                else PROP_TEXT
        if not how and r.get("kind") == "BURNED_TEXT" and prop_of(uid, r, src):
            how = PROP_TEXT
        if not how and r.get("kind") == "BURNED_TEXT":
            # OUR_CAPTION_ROWS_V1: an opinion-only burn where the local OCR read nothing but our caption rows
            how = (r.get("measured_text_class") or (src or {}).get("measured_text_class")
                   or opinion_burn_class({**(src or {}), **r,
                                          "sources": (src or {}).get("sources") or [r.get("source")]},
                                         caption_measure, segments))
        removed = uid in set(map(str, text_removed or ()))
        burns.append({**{k: r.get(k) for k in ("kind", "unit_id", "window", "state") if r.get(k) is not None},
                      "source": "FINAL_FIX_UNRESOLVED", "blocking": not how and not removed,
                      **({"accepted": how} if how else {}),
                      **({"resolved_by": "LOCAL_TEXT_REMOVAL"} if removed else {})})
    stray: list[dict[str, Any]] = []
    mouths: list[dict[str, Any]] = []
    for row in suspect_checks or []:
        sus = row.get("suspect") or {}
        decision = _suspect_decision(row)
        if decision == "DISMISSED":
            continue
        if sus.get("kind") == "burned_text":
            w = sus.get("window")
            if any(_near(w, b.get("window"), DEDUPE_S) for b in burns if b.get("window")):
                continue
            uid = unit_of(w, sus.get("unit"))
            how = burn_acceptance(row) or burn_acceptance(sus)
            # rule A: a run in our band whose rows are parts of the unit's lines, or the same unit's accepted band burn
            if not how and uid in partial_units and parts_partial(sus.get("text"), uid):
                how = BURN_ACCEPTED_PARTIAL
            # SCENE_CHUNK option A: the chunk's own correct dialogue captions (our subtitles are off there)
            if not how and uid in set(map(str, captions_off or ())) and parts_partial(sus.get("text"), uid):
                how = CHUNK_CAPTIONS_OFF
            if not how and sus.get("outside_subtitle_band"):
                how = OUTSIDE_BAND_TEXT
            if not how and measured_text_class(caption_measure, w) == OUTSIDE_BAND_TEXT:
                how = OUTSIDE_BAND_TEXT  # every run the local OCR read there is centred outside our band
            if not how and prop_of(uid, row, sus):
                how = PROP_TEXT
            burns.append({"kind": "BURNED_TEXT", "window": w, "text": sus.get("text"), "where": sus.get("where"),
                          "decision": decision, "source": "LOCAL_OCR",
                          **({"unit_id": uid} if uid else {}),
                          "blocking": decision == "CONFIRMED" and not how,
                          **({"accepted": how} if how else {})})
        elif sus.get("kind") == "stray_voice":
            stray.append({"unit": sus.get("unit"), "window": sus.get("window"), "heard": sus.get("heard"),
                          "decision": decision, "source": "LOCAL_ASR"})
        elif sus.get("kind") == "silent_mouth" and decision == "CONFIRMED":
            mouths.append({"unit": sus.get("unit"), "window": sus.get("window"), "decision": decision,
                           "source": "S7_SILENT_UNIT_MUTE"})
    units = (plan_parity or {}).get("units") or []
    no_units = [{k: r.get(k) for k in ("unit_id", "window", "reasons", "severity") if r.get(k) is not None}
                | ({"window": [r.get("start"), r.get("end")]} if r.get("start") is not None else {})
                for r in units if r.get("delivered") == "NO"]
    missing = [r.get("unit_id") for r in units if r.get("delivered") == "NOT_IN_CUT"]
    present = {"RUNTIME_SHORT": bool(runtime.get("short")), "BURN_UNRESOLVED": bool(burns),
               "STRAY_VOICES": bool(stray), "PLAN_NO_UNITS": bool(no_units), "SILENT_MOUTH": bool(mouths)}
    blocking = {"RUNTIME_SHORT": bool(runtime.get("short")),
                "BURN_UNRESOLVED": any(b.get("blocking") for b in burns),
                "STRAY_VOICES": bool(stray), "PLAN_NO_UNITS": bool(no_units), "SILENT_MOUTH": bool(mouths)}
    # SCENE_CHUNK option A (owner 2026-12-01, 0899 E22): a chunk whose correct-text dialogue burn (whole or part)
    # replaced our subtitles is an accepted cosmetic defect of its own kind ("captions_off": S7 dropped every cue)
    off = set(map(str, captions_off or ()))
    for b in burns:
        if str(b.get("unit_id") or "") in off and b.get("accepted") in (BURN_ACCEPTED_PARTIAL, BURN_ACCEPTED):
            b["accepted"] = CHUNK_CAPTIONS_OFF
    accepted = [{**{k: b.get(k) for k in ("kind", "unit_id", "window", "text", "source") if b.get(k) is not None},
                 "accepted": b["accepted"],
                 "note": ("H3 burned a verbatim part of the unit's line next to our full subtitle (kept)"
                          if b["accepted"] == BURN_ACCEPTED_PARTIAL else
                          "writing on a prop in the scene, not a caption" if b["accepted"] == PROP_TEXT else
                          "text on a sign / prop / the set outside our subtitle band (recorded only, owner 2026-11-30)"
                          if b["accepted"] == OUTSIDE_BAND_TEXT else
                          "H3 burned the unit's dialogue as captions (correct text); our subtitles are off for the "
                          "whole unit / chunk" if b["accepted"] == CHUNK_CAPTIONS_OFF else
                          "local OCR read only our own caption rows there: not a model burn"
                          if b["accepted"] == OUR_CAPTION_ONLY else
                          "the burned line is exactly our line (our duplicate dropped)")}
                for b in burns if b.get("accepted") in (BURN_ACCEPTED_PARTIAL, PROP_TEXT, CHUNK_CAPTIONS_OFF,
                                                        OUTSIDE_BAND_TEXT, OUR_CAPTION_ONLY)]
    return {"runtime": runtime, "unresolved_burns": burns, "stray_voices": stray, "plan_no_units": no_units,
            "accepted_cosmetic": accepted,
            "silent_mouths": mouths, "plan_not_in_cut": missing,
            "count": int(bool(runtime.get("short"))) + len(burns) + len(stray) + len(no_units) + len(mouths),
            "classes": [c for c in OBJECTIVE_CLASSES if present[c]],
            "blocking_classes": [c for c in OBJECTIVE_CLASSES if blocking[c]]}


def release_policy(objective: dict[str, Any] | None, env: dict[str, str] | None = None) -> dict[str, Any]:
    """The release decision on the objective defects (owner 2026-11-23, option iii).  ``blocks`` = the switch is ON
    and a defect of a blocking class is present; ``hold`` is then RELEASE_HELD:<classes>.  A hold is recorded and
    the episode skipped by the X2C publisher and queued for a redo -- it never stops the line."""
    on = release_block_objective_defects(env)
    scope = release_block_classes(env)
    held = [c for c in (objective or {}).get("blocking_classes") or [] if c in scope]
    blocks = on and bool(held)
    return {"release_block_objective_defects": on, "block_classes": sorted(scope), "held_classes": held,
            "would_block": bool(held), "blocks": blocks, "classes": list((objective or {}).get("classes") or []),
            "action": RELEASE_HELD if blocks else "RELEASE",
            **({"hold": f"{RELEASE_HELD}:{','.join(held)}"} if blocks else {}),
            "switch": f"{RELEASE_POLICY_ENV} on|off, {RELEASE_CLASSES_ENV}=<classes>|all|none "
                      "(final_fix_round.RELEASE_BLOCK_OBJECTIVE_DEFECTS / RELEASE_BLOCK_CLASSES)",
            "note": "owner 2026-11-23: hold the X2C release only for a short runtime or unresolved burned text; "
                    "the line never waits (redo candidate, next episode proceeds)"}


def release_hold(record: dict[str, Any] | None) -> str:
    """'RELEASE_HELD:<classes>' when the record's release policy holds the episode, else ''."""
    policy = (record or {}).get("release_policy") if isinstance(record, dict) else None
    return str((policy or {}).get("hold") or "") if (policy or {}).get("blocks") else ""


def objective_summary(record: dict[str, Any] | None) -> dict[str, Any]:
    record = record if isinstance(record, dict) else {}
    out: dict[str, Any] = {}
    parity = record.get("plan_parity") or {}
    if parity:
        out["plan_parity"] = {k: parity.get(k) for k in ("delivered", "total", "note", "no_units") if k in parity}
    obj = record.get("objective_defects") or {}
    if obj:
        out["objective_defects"] = {"count": obj.get("count", 0), "classes": obj.get("classes") or [],
                                    **({"runtime_ratio": obj["runtime"].get("ratio")} if obj.get("runtime") else {})}
    policy = record.get("release_policy") or {}
    if policy:
        out["release_policy"] = {k: policy.get(k) for k in ("release_block_objective_defects", "would_block", "blocks")}
        if policy.get("blocks"):
            out["release_hold"] = policy.get("hold")
    return out


def objective_note(record: dict[str, Any] | None) -> str:
    """'plan parity: n/m delivered; objective defects k (...)' for the fleet note, '' when not recorded."""
    s = objective_summary(record)
    parts = []
    if s.get("plan_parity"):
        parts.append(str(s["plan_parity"].get("note") or ""))
    obj = s.get("objective_defects") or {}
    if obj.get("count"):
        parts.append(f"objective defects {obj['count']} ({','.join(obj.get('classes') or [])})")
    if s.get("release_hold"):
        parts.append(f"{s['release_hold']} (not sent to X2C; redo candidate)")
    return "; ".join(p for p in parts if p)


def objective_lines(record: dict[str, Any] | None) -> list[str]:
    """CHECKPOINT lines: per-unit plan parity and the objective defects at release with the policy switch."""
    record = record if isinstance(record, dict) else {}
    parity, obj, policy = (record.get("plan_parity") or {}, record.get("objective_defects") or {},
                           record.get("release_policy") or {})
    lines: list[str] = []
    if parity:
        lines.append(f"* {parity.get('note')}" + (f" — NO: {', '.join(parity.get('no_units') or [])}"
                                                  if parity.get("no_units") else ""))
        for row in [r for r in parity.get("units") or [] if r.get("delivered") not in ("YES", None)][:20]:
            lines.append(f"  * `{row.get('unit_id')}` {row.get('delivered')} {row.get('severity') or ''} "
                         f"{', '.join(row.get('reasons') or [])} {str(row.get('seen') or '')[:60]}".rstrip())
    if obj:
        rt = obj.get("runtime") or {}
        lines.append(f"* objective defects at release: {obj.get('count', 0)}"
                     + (f" — runtime {rt.get('runtime_seconds')} s vs target {rt.get('target_seconds')} s "
                        f"({rt.get('ratio')}{', SHORT' if rt.get('short') else ''})" if rt else "")
                     + f"; unresolved burns {len(obj.get('unresolved_burns') or [])} "
                       f"(blocking {sum(1 for b in obj.get('unresolved_burns') or [] if b.get('blocking'))}"
                       + (f", accepted cosmetic {len(obj['accepted_cosmetic'])}: "
                          + ", ".join(f"{a.get('unit_id') or '?'} {a.get('accepted')}" for a in obj["accepted_cosmetic"][:6])
                          if obj.get("accepted_cosmetic") else "")
                       + "), stray voices "
                       f"{len(obj.get('stray_voices') or [])}, plan NO units {len(obj.get('plan_no_units') or [])}"
                     + (f", not in cut {len(obj['plan_not_in_cut'])}" if obj.get("plan_not_in_cut") else ""))
    if policy:
        lines.append(f"* release policy `release_block_objective_defects` = "
                     f"{'ON' if policy.get('release_block_objective_defects') else 'OFF'} for "
                     f"{', '.join(policy.get('block_classes') or []) or 'no class'} — "
                     + (f"**{policy.get('hold')}**: not sent to X2C, queued as a redo candidate; the line goes on"
                        if policy.get("blocks") else "release")
                     + f" ({policy.get('switch')})")
    return lines


def write_record(path: Path, record: dict[str, Any]) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(json.dumps({"schema": SCHEMA, **record}, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    tmp.replace(path)
    return path
