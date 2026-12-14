#!/usr/bin/env python3
"""Engine-triggered controlled redo after an objective Q2 FAIL (CAMERA_GRAMMAR_V1, line owner 2026-10-26).

Device 1101 E24 review (2026-11-23): the submitted video_q2 VLM answers that compare the clip with the plan -- a
reversed role, a person outside the declared cast, the wrong location, a modern object in a pre-modern world -- are
objective failures too (``with_vlm_failures``); they are classified once the review is in, under the same
one-redo-per-unit rule and episode headroom (no new budget).

Lab Holmes E04: the dispatch asked Codex for the §5 redo of units whose objective Q2 measurement failed and
Codex skipped it.  The pipeline now decides it itself, right after ``video_q2_builder prepare`` measured the
clips and before the video_q2 review is requested:

* candidates: units whose ``prepare.json`` records ``letterbox`` (the decoded clip is not ~9:16 or carries
  letterbox / pillarbox bands -- a technical defect, every render style, line owner 2026-11-19), ``face_count`` (duplicates / extra people), ``wrong_face``
  (a declared character rendered with another character's face, line owner 2026-11-19),
  ``speaker_framing`` or ``push_in`` (locked camera, face width +50 %; line owner 2026-10-29, lab E08) FAIL —
  duplicates first, then speaker framing, then push-in, then the §5 viewer order (earlier units first);
* a unit whose current clip the line owner already accepted under a Q2 review kind (an active GATE_FAIL_ACCEPTANCE
  order of a ``Q2_ACCEPTANCE_GATES`` gate bound to that clip's sha) is not redone: the owner kept it, a redo would spend credits against the order (field
  device …1324 E01, 2026-11-06: 6 of 8 auto-redos were units the owner had just accepted);
* each unit at most once (``<EP>_S6_WAVE_STATE.json`` ``q2_auto_redo``, keyed by unit, with the failed clip
  sha); a unit already redone, or one the budget headroom cannot cover, goes to the review and the §5
  default accept exactly as before;
* cost per unit = the unit's video price (HopsAPI per-second estimate on the router) + one own keyframe
  (~11 credits) when the failure needs a new start frame (face count / speaker framing; a push-in redo keeps
  its start frame and only states the measured problem in the prompt, ``PROMPT_NOTES``); units are taken while
  the cumulative cost stays within the episode headroom (stop at the first unit that does not fit);
* the redo itself is the existing machinery: the clip is parked to ``video/_superseded_<run>_q2_auto_redo``;
  the S6 wave loop then parks the start frame (``redo_switch_start_frames``), generates the unit's own
  keyframe through S5 and submits the single unit in its own wave.  Reviews that this produces (keyframe Q1,
  start-frame evidence, the new Q2) are requested as usual and answered by the operator agent.
"""

from __future__ import annotations

import re
from typing import Any, Callable

#: video_q2 VLM answers compared with the plan (device 1101 E24 review, 2026-11-23): a reversed role (the blade at the
#: heroine's own throat), an invented principal (a stranger's hand, a kneeling armoured figure), the wrong place (a
#: paddy field for a teahouse) and an anachronistic object (eyeglasses in a xianxia world).  Question -> failure key
#: mirrors vlm_review_protocol.VLM_OBJECTIVE_FAILURES.
VLM_QUESTION_FAILURES = {
    "action_roles_as_planned": "role_reversed",
    # 焚骨宴 E01/E02 (2026-12-05): a written action (the offered basin, the entrance, the blow) never happened
    "planned_actions_happen": "beat_missing",
    "no_person_outside_declared_cast": "invented_person",
    # line owner 2026-11-24 (JA E11, device ...1485): a disembodied off-screen hand shaking a character's hand
    "no_offscreen_limb_reaching_in": "invented_person",
    "location_matches_scene": "wrong_location",
    "no_modern_object_in_period_world": "anachronism",
    # line owner 2026-11-24 (KO E01 0:32, device ...1437): an oily / wet-looking face
    "skin_finish_natural": "skin_sheen",
}
VLM_FAILURES = tuple(dict.fromkeys(VLM_QUESTION_FAILURES.values()))
#: letterbox / non-9:16 clip (technical, 2026-11-19, av_evidence_pack.clip_letterbox) > duplicates > wrong character
#: face (2026-11-19, video_q2_builder.wrong_face_verdict) > the VLM plan failures (2026-11-23) > speaker framing >
#: push-in
FAILURE_PRIORITY = ("letterbox", "face_count", "wrong_face", "invented_person", "role_reversed", "wrong_location",
                    "anachronism", "silent_speech", "extra_speech", "skin_sheen", "speaker_framing", "push_in",
                    "beat_missing")
#: a unit whose only failure is a skipped planned action is redone at most up to this many credits per episode
#: (owner cost rule 2026-12-05: cost-neutral or <= 10 credits an episode); other failures keep their own rule
BEAT_REDO_EPISODE_CREDITS = 10
#: REDO_SHARE_CAP_V1 (Mac line L02 E03, 2026-12-09: 8 of 11 units of a 40 s sword clip were auto-redone): at most this
#: share of an episode's units (rounded up, at least 1) is auto-redone, the worst failures first (FAILURE_PRIORITY);
#: the rest go to the review and the default accept as before.  ``NALU_Q2_AUTO_REDO_SHARE`` overrides (1 = no cap).
REDO_UNIT_SHARE = 0.35
#: never fewer than this many redos an episode (a short episode keeps its few worst units)
REDO_UNIT_FLOOR = 3


def redo_unit_cap(units: int, share: float | None = None) -> int | None:
    """Most units an episode may auto-redo: ceil(share x units), >= REDO_UNIT_FLOOR; None = no cap (share >= 1)."""
    import math
    import os
    try:
        share = float(os.environ.get("NALU_Q2_AUTO_REDO_SHARE") or (REDO_UNIT_SHARE if share is None else share))
    except ValueError:
        share = REDO_UNIT_SHARE
    if share >= 1:
        return None
    return max(REDO_UNIT_FLOOR, math.ceil(max(0.0, share) * max(0, int(units))))
#: technical failures measured on the decoded clip itself: redo-eligible in every render style and also when
#: CAMERA_GRAMMAR_V1 is off (the InsightFace failures are not).  ``silent_speech`` (line owner 2026-11-24, KO E01
#: 0:39 on device ...1437: a man talked with no sound): a voice the VAD hears in a unit with no scripted line --
#: S7 mutes it, which leaves the lips moving in silence, so the take is redone once with the closed-mouth sentence
#: ``extra_speech`` (1205 E17 2026-11-29: H3 read the prompt's performance prose aloud around the line --
#: video_q2_builder.extra_speech_check, the precision half of the dialogue ASR check): redone once, every style
TECHNICAL_FAILURES = ("letterbox", "silent_speech", "extra_speech")
#: failures that are not InsightFace measurements: eligible in every render style and without CAMERA_GRAMMAR_V1
STYLE_INDEPENDENT_FAILURES = TECHNICAL_FAILURES + VLM_FAILURES
#: failures whose redo parks the start frame and generates the unit's own keyframe (nalu_pipeline.redo_switch_start_frames);
#: a wrong face is usually inherited from the start frame, so it gets its own keyframe too -- and so are an invented
#: person, a reversed role, the wrong place or a modern object (all visible in the opening frame H3 continues)
NEW_START_FRAME_FAILURES = ("speaker_framing", "face_count", "wrong_face",
                            *(f for f in VLM_FAILURES if f != "beat_missing"))
#: a skipped planned action is not in the opening frame: its redo keeps the start frame (video only, no keyframe)
#: Q2 failures about WHO is on screen (an extra / duplicated person, a declared character with another face).  In a
#: hard continuation (the start frame is the previous unit's real tail) these are usually inherited from that tail,
#: so the one paid redo may switch the unit to its own keyframe (nalu_pipeline.redo_switch_start_frames, 2026-12-05
#: cluster-2 焚骨宴 E02 VU-002/003: re-shooting from the same wrong-cast tail is a byte-identical request).
CAST_IDENTITY_FAILURES = ("face_count", "wrong_face", "invented_person")
#: Review kinds whose line-owner acceptance of a clip covers the Q2 failures this module redoes: the video_q2
#: admission overlay gate and the registered VIDEO_ASSEMBLY gates (video_q2_builder.Q2_ACCEPTANCE_GATE_ID /
#: REQUIRED_GATES).  An acceptance of another review kind bound to the same clip -- e.g. a POST-GENERATION-QA-ADMISSION
#: plot acceptance, which itself says "Q2 checks independently" -- never suppresses the mandatory first Q2 redo
#: (2026-12-05, 焚骨宴 E02 seq66).
Q2_ACCEPTANCE_GATES = ("VIDEO-Q2-ASSEMBLY-ADMISSION", "CHARACTER-IDENTITY-ADMISSION", "SCENE-AUTHORITY-LOCK",
                       "ACTION-SHOT-DESIGN-AND-STATE-HANDOFF", "PERIOD-ANACHRONISM-LOCK", "DEFECT-TIER-TOLERANCE")
OWN_KEYFRAME_CREDITS = 11  # Giggle price; nalu_pipeline costs it per image provider (image_batch_credits)
STATE_KEY = "q2_auto_redo"
#: failure -> the task/unit field value the redo's H3 prompt carries (``h3_redo_findings``); the renderer states
#: the measured problem in plain words (h3_provider_english_contract.REDO_FINDING_SENTENCES)
REDO_FINDINGS_FIELD = "h3_redo_findings"
PROMPT_NOTES = {"push_in": "push_in", "silent_speech": "silent_speech", "extra_speech": "extra_speech",
                "skin_sheen": "skin_sheen",
                "invented_person": "invented_person", "beat_missing": "beat_missing"}


def needs_own_keyframe(failures: list[str]) -> bool:
    return any(f in NEW_START_FRAME_FAILURES for f in failures)


def redo_findings(state: dict[str, Any] | None, unit_id: str) -> list[str]:
    """The prompt findings of a unit the engine redid (wave-state ``q2_auto_redo`` record), [] otherwise.  Kept
    for good once recorded, so a later recompile keeps the prompt the redo was submitted with.  ``ride_along``
    findings (a 「油腻」 the free de-shine handles, OILY_DESHINE_V1) join the prompt of a redo bought for another
    failure at no extra cost."""
    row = ((state or {}).get(STATE_KEY) or {}).get(unit_id) or {}
    keys = list(dict.fromkeys([*(row.get("failures") or []), *(row.get("ride_along") or [])]))
    return [PROMPT_NOTES[f] for f in keys if f in PROMPT_NOTES]


def vlm_objective_failures(answers: dict[str, Any] | None) -> list[str]:
    """The failure keys a submitted video_q2 item's answers earn (FAIL on a VLM_QUESTION_FAILURES question)."""
    return [key for question, key in VLM_QUESTION_FAILURES.items()
            if str((answers or {}).get(question) or "").upper() == "FAIL"]


#: OILY_BAR_V1 (owner rule B 2026-12-11): a Q2 skin defect (its code or wording names the skin finish)
_SKIN_CODE = re.compile(r"SKIN|OIL|SHEEN|SHIN|WAX|GLOSS|SPECULAR|PLASTIC", re.IGNORECASE)
_SKIN_WORDS = re.compile(r"油|蜡|塑料|皮肤|肤质|肤色|磨皮|oily|greasy|waxy|skin", re.IGNORECASE)
#: severities of a MILD 油腻 judgement (the reviewer's own grading); P0 / P1 or none given is clearly bad
OILY_MILD_SEVERITIES = frozenset({"P2", "P3"})


#: OILY_DESHINE_V1 (owner 2026-12-14, 焚骨宴 E12 de-shine A/B): every 「油腻」 judgement -- mild or severe -- is recorded
#: and left to the free S7 face de-shine (tools/face_deshine.py); never a paid S6 redo.  NALU_OILY_PAID_REDO=1 reverts
#: to OILY_BAR_V1 (a P0 / P1 skin defect is redone once)
OILY_PAID_REDO_ENV = "NALU_OILY_PAID_REDO"
OILY_DESHINE_RULE = "OILY_DESHINE_V1"
#: failures whose prompt sentence rides along with a redo bought for another failure (no extra credits)
RIDE_ALONG_KEY = "skin_sheen"


def oily_by_deshine(env: dict[str, str] | None = None) -> bool:
    """True (default since the owner's approval 2026-12-14) when 「油腻」 is handled by the free S7 de-shine."""
    import os
    raw = str((os.environ if env is None else env).get(OILY_PAID_REDO_ENV) or "").strip().lower()
    return raw not in ("1", "true", "yes", "on")


def q2_oily_no_redo(item: dict[str, Any] | None) -> bool:
    """True when a video_q2 item fails ``skin_finish_natural`` and that earns no paid redo: always while the free
    de-shine handles 「油腻」 (:func:`oily_by_deshine`), else only a mild one (:func:`q2_oily_mild`)."""
    item = item if isinstance(item, dict) else {}
    if str((item.get("answers") or {}).get("skin_finish_natural") or "").upper() != "FAIL":
        return False
    return oily_by_deshine() or q2_oily_mild(item)


def _skin_defect(d: dict[str, Any]) -> bool:
    return "skin_finish_natural" in (d.get("question_ids") or []) or bool(_SKIN_CODE.search(str(d.get("code") or ""))) \
        or bool(_SKIN_WORDS.search(str(d.get("description") or "")))


def q2_severe_only_skin(item: dict[str, Any] | None) -> bool:
    """True when every P0 / P1 defect a video_q2 item lists is a skin-finish one (or none is listed): its
    ``no_p0_or_p1_defect`` FAIL is the 「油腻」 finding itself, not another defect.  Pure."""
    item = item if isinstance(item, dict) else {}
    severe = [d for d in item.get("defects") or [] if isinstance(d, dict)
              and str(d.get("severity") or "").upper() in ("P0", "P1")]
    return all(_skin_defect(d) for d in severe)


def q2_oily_mild(item: dict[str, Any] | None) -> bool:
    """True when a video_q2 item fails ``skin_finish_natural`` only MILDLY: every skin defect it lists is P2 / P3
    (owner rule B 2026-12-11, 焚骨宴 E09: after the redo sentence Q2 still graded 油光 P2 on VU-004/005/009).  A mild
    油腻 earns no paid redo -- it is recorded and accepted under the default terms.  No skin defect listed, or any
    P0 / P1 one, is clearly bad (the redo as before).  Pure."""
    item = item if isinstance(item, dict) else {}
    if str((item.get("answers") or {}).get("skin_finish_natural") or "").upper() != "FAIL":
        return False
    skin = [d for d in item.get("defects") or [] if isinstance(d, dict) and (
        "skin_finish_natural" in (d.get("question_ids") or []) or _SKIN_CODE.search(str(d.get("code") or ""))
        or _SKIN_WORDS.search(str(d.get("description") or "")))]
    return bool(skin) and all(str(d.get("severity") or "").upper() in OILY_MILD_SEVERITIES for d in skin)


def with_vlm_failures(prepare_rows: dict[str, dict[str, Any]], review: dict[str, Any] | None
                      ) -> dict[str, dict[str, Any]]:
    """``prepare_rows`` with each unit's VLM objective failures from the submitted video_q2 ``review`` added as
    ``{<key>: {"status": "FAIL", "source": "VIDEO_Q2_VLM", ...}}``.  Pure; a unit the review does not cover, or a
    review item whose clip sha differs from the prepared one, adds nothing."""
    out = {uid: dict(row or {}) for uid, row in (prepare_rows or {}).items()}
    for item in (review or {}).get("items") or []:
        if not isinstance(item, dict):
            continue
        request_item = item.get("request_item") or {}
        uid = str(request_item.get("unit_id") or item.get("item_id") or "")
        if uid not in out:
            continue
        reviewed = {str(m.get("sha256") or "") for m in request_item.get("media") or []
                    if isinstance(m, dict) and str(m.get("role") or "") == "UNIT_VIDEO"}
        current = str(out[uid].get("media_sha256") or "")
        if current and reviewed and current not in reviewed:
            continue
        for question, key in VLM_QUESTION_FAILURES.items():
            if str((item.get("answers") or {}).get(question) or "").upper() == "FAIL":
                if question == "skin_finish_natural" and q2_oily_no_redo(item):
                    # OILY_DESHINE_V1 (owner 2026-12-14): recorded, the free S7 face de-shine handles it; with the
                    # revert switch only a mild one (OILY_BAR_V1, owner rule B 2026-12-11) -- no paid redo
                    deshine = oily_by_deshine()
                    out[uid]["skin_sheen_mild"] = {
                        "status": "DESHINE_HANDLED" if deshine else "MILD_ACCEPTED", "source": "VIDEO_Q2_VLM",
                        "question": question, "rule": OILY_DESHINE_RULE if deshine else "OILY_BAR_V1",
                        "observation": str(item.get("observation") or "")[:300]}
                    continue
                out[uid][key] = {"status": "FAIL", "source": "VIDEO_Q2_VLM", "question": question,
                                 "observation": str(item.get("observation") or "")[:300]}
    return out


def objective_failures(prepare_row: dict[str, Any], *, technical_only: bool = False) -> list[str]:
    # render_style=anime: the InsightFace measurements are NOT_APPLICABLE to anime faces -- never a paid redo; the
    # technical letterbox check and the VLM plan answers apply to every style
    if technical_only or str((prepare_row or {}).get("render_style") or "").lower() == "anime":
        keys: tuple[str, ...] = tuple(k for k in FAILURE_PRIORITY if k in STYLE_INDEPENDENT_FAILURES)
    else:
        keys = FAILURE_PRIORITY
    return [key for key in keys if ((prepare_row or {}).get(key) or {}).get("status") == "FAIL"]


def beat_credits_spent(attempted: dict[str, Any] | None) -> int:
    """Credits already spent this episode on redos whose only failure was a skipped planned action."""
    return sum(int((row or {}).get("cost") or 0) for row in (attempted or {}).values()
               if isinstance(row, dict) and list(row.get("failures") or []) == ["beat_missing"])


def plan(prepare_rows: dict[str, dict[str, Any]], attempted: dict[str, Any], *, headroom: int | None,
         unit_cost: Callable[[str], int], unit_order: list[str] | None = None,
         owner_accepted: dict[str, Any] | None = None, technical_only: bool = False,
         beat_credit_cap: int | None = BEAT_REDO_EPISODE_CREDITS) -> dict[str, Any]:
    """Which units the engine redoes now.  Pure: no I/O.

    ``prepare_rows`` unit -> prepare.json row; ``attempted`` the wave-state ``q2_auto_redo`` map;
    ``headroom`` credits left under the episode cap (None = unknown -> nothing is redone);
    ``owner_accepted`` unit -> order seq of a line-owner Q2-kind acceptance (``Q2_ACCEPTANCE_GATES``) bound to the
    unit's current clip sha; the caller scopes it, an acceptance of another review kind never belongs here."""
    order = {uid: index for index, uid in enumerate(unit_order or sorted(prepare_rows))}
    candidates = []
    for uid, row in prepare_rows.items():
        failed = objective_failures(row, technical_only=technical_only)
        if failed:
            candidates.append((FAILURE_PRIORITY.index(failed[0]), order.get(uid, len(order)), uid, failed))
    candidates.sort()
    selected: list[dict[str, Any]] = []
    skipped: list[dict[str, Any]] = []
    spent = 0
    budget_stop = False
    beat_left = None if beat_credit_cap is None else int(beat_credit_cap) - beat_credits_spent(attempted)
    unit_cap = redo_unit_cap(len(unit_order or prepare_rows))
    redo_left = None if unit_cap is None else unit_cap - len(attempted or {})
    for _, _, uid, failed in candidates:
        if uid in (attempted or {}):
            skipped.append({"unit_id": uid, "failures": failed, "reason": "ALREADY_REDONE_ONCE"})
            continue
        if redo_left is not None and redo_left <= 0 and uid not in (owner_accepted or {}):
            skipped.append({"unit_id": uid, "failures": failed, "reason": "REDO_UNIT_SHARE_CAP", "cap": unit_cap})
            continue
        if uid in (owner_accepted or {}):
            skipped.append({"unit_id": uid, "failures": failed, "reason": "LINE_OWNER_ACCEPTED_THIS_CLIP",
                            "order_seq": (owner_accepted or {})[uid]})
            continue
        cost = int(unit_cost(uid))
        if failed == ["beat_missing"] and beat_left is not None and cost > beat_left:
            skipped.append({"unit_id": uid, "failures": failed, "reason": "BEAT_REDO_EPISODE_CAP", "cost": cost,
                            "cap_left": beat_left})
            continue
        if headroom is None:
            skipped.append({"unit_id": uid, "failures": failed, "reason": "BUDGET_HEADROOM_UNKNOWN", "cost": cost})
            continue
        if budget_stop or spent + cost > int(headroom):
            budget_stop = True
            skipped.append({"unit_id": uid, "failures": failed, "reason": "BUDGET_HEADROOM_SHORT", "cost": cost})
            continue
        spent += cost
        if redo_left is not None:
            redo_left -= 1
        if failed == ["beat_missing"] and beat_left is not None:
            beat_left -= cost
        ride = [RIDE_ALONG_KEY] if (prepare_rows.get(uid) or {}).get("skin_sheen_mild") \
            and RIDE_ALONG_KEY not in failed else []
        selected.append({"unit_id": uid, "failures": failed, "cost": cost,
                         "failed_clip_sha256": (prepare_rows.get(uid) or {}).get("media_sha256"),
                         **({"ride_along": ride} if ride else {})})
    return {"selected": selected, "skipped": skipped, "planned_credits": spent, "headroom": headroom}
