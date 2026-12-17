#!/usr/bin/env python3
"""L4 director pass (BILI_V1 only; CHANGE_SPEC WP3, line owner 2026-11-23, Bilibili benchmark ep2 + ep3).

The writer's screenplay (L3: dialogue, action lines, props, shot order) is the content.  This pass is the director:
it turns each line into TV coverage and may only set *framing* --

- the listener's ``face_visibility`` (over-the-shoulder ``OTS_LISTENER`` by default in a scene with >= 2 people;
  a writer-declared OTS / back / ``SOFT_PROFILE`` / off-screen listener is kept);
- ``camera_plan`` motion (locked by default; ONE slow push-in per scene, on the line the writer marked as the
  scene's hardest one: ``prompt_spec.hardest_line: true``; a ``beat_role: TURN`` line when nothing is marked);
- ``target_seconds`` (+1.5 s on a speaking shot that opens on an authored lead-in reaction);
- the ``prompt_spec.director`` block (what it decided and why) and the contract-level ``director_pass`` stamp.

It may NOT change dialogue text, action text, reaction text, props or shot order.  :func:`content_fingerprint`
hashes exactly those before and after; a mismatch is the INTEGRITY code ``DIRECTOR_CHANGED_CONTENT`` (never
admitted).

Reactions follow the owner's cheap rule (2026-11-23).  After every ``ATTACK / REVEAL / PUNCHLINE / TURN / PAYOFF``
line the person it lands on reacts, in order of preference:

  (a) in the same shot, as the in-frame (OTS / two-shot) listener: ``action.listener_reaction(_en)``;
  (b) in the first 1-2 s of the next shot, which belongs to the reacting character:
      ``action.lead_in_reaction(_en)`` ("for the first 1.5 s, before speaking, X ...");
  (c) a dedicated silent reaction close-up (``beat_role: REACTION``), at most 3 per episode, only after a
      ``REVEAL / TURN / ENDING`` beat (or as the episode's last shots).

:func:`reaction_coverage` measures it; ``script_pacing_check`` turns it into the taste codes
``REACTION_BEAT_UNCOVERED`` / ``DEDICATED_REACTION_OVER`` under BILI_V1.

Silence: one ``beat_role: MUSIC_PASSAGE`` run per episode (3-4 silent shots, <= 8 s together) is allowed (the same
marker WP5 mixes the passage's music on).

Research report craft (owner 2026-12-03, the intern's breakdown of 8 benchmark short dramas; framing + records
only, no gate, no added shot): at an information-change beat (``INFO_CHANGE_ROLES``: reveal, threat, deal / payoff,
reversal) the reactor's reply that opens on an authored lead-in reaction is a *reaction cut* (``director.reaction_cut``,
framed on the reactor's face: an MCU single on 9:16, an over-the-shoulder MCU on 16:9); the writer's prop close-up
next to such a beat is an *evidence insert* (``director.evidence_insert``: CLOSE_UP, <= 2 per episode, exempt from the
silent-unit and insert-cap advisories); ``metrics.research_craft`` records each beat's reaction mode, the reaction-shot
share (15-35 %) and the estimated no-dialogue share of the cut (15-30 %), with advisories outside those ranges.

English lines (2026-12-07, the intern's ReelShort EP01 breakdown; ``dialogue_language`` en only): reaction-share target
30-45 % (``REACTION_SHARE_RANGE_EN``; a speaking two-shot whose listener's authored reaction plays on a face counts),
a reply opening on its listener's lead-in reaction is a reaction cut after ANY line, and the 9:16 coverage mix plays
up to one line in four with an authored listener reaction as a two-shot.  All languages: the scene card's
``result_shot`` (``prompt_spec.scene_result`` on the scene's last shot) is marked ``director.result_shot`` and that
shot's framing is kept.

WP6 hooks (``craft_ledger.director_hints``, optional import): an object-first entrance that tilts / pushes / pans to
the face is that scene's one move; a ``mirror_of`` scene's first shot reuses the mirrored scene's camera setup; more
dedicated inserts than WP6's cap get the zero-cost insert-alternative advisory.

LEGACY contracts are returned unchanged (byte-identical): :func:`direct` is a no-op unless the profile is BILI_V1.
CLI: ``python3 director_pass.py CONTRACT.json [--write] [--force] [--report OUT.json]``.
"""

from __future__ import annotations

import argparse
import copy
import hashlib
import json
import re
import sys
from pathlib import Path
from typing import Any

try:
    from tools import craft_profile as _cp
except ModuleNotFoundError:  # runtime tools dir only
    import craft_profile as _cp
try:
    from tools import steady_take as _take
except ModuleNotFoundError:  # runtime tools dir only
    if str(Path(__file__).resolve().parents[4] / "tools") not in sys.path:
        sys.path.append(str(Path(__file__).resolve().parents[4] / "tools"))
    import steady_take as _take

SCHEMA = "nalu.director_pass.v1"
VERSION = "1"
PROFILE = "BILI_V1"

#: beats after which the person the line lands on must react (a / b / c)
TRIGGER_ROLES = frozenset({"ATTACK", "REVEAL", "PUNCHLINE", "TURN", "PAYOFF"})
#: a dedicated silent reaction close-up is only for these beats (or the episode's ending)
DEDICATED_ALLOWED_AFTER = frozenset({"REVEAL", "TURN", "ENDING"})
DEDICATED_REACTION_MAX = 3
REACTION_ROLE = "REACTION"
MUSIC_PASSAGE_ROLE = "MUSIC_PASSAGE"
MUSIC_PASSAGE_SECONDS_MAX = 8.0
MUSIC_PASSAGES_MAX = 1
#: a lead-in reaction adds this much to the speaking shot (CHANGE_SPEC WP3 L4 7: <= +2 s)
LEAD_IN_SECONDS = 1.5
UNIT_MIN_SECONDS = 4.0          # historical HopsAPI H3 floor; live value: unit_min_seconds() (tools/h3_limits.py)
#: authored cuts / reverse angles the director adds per episode (each = one more start keyframe; WP2 compiles every
#: transition CONTINUOUS_ACTION, cost-neutral).  Turns first, then reveals, then payoffs / attacks / punchlines.
AUTHORED_CUT_MAX = 3
CUT_PRIORITY = {"TURN": 0, "REVEAL": 1, "PAYOFF": 2, "ATTACK": 2, "PUNCHLINE": 2}
CUT_MODES = frozenset({"MOTIVATED_CUT", "REACTION_CUT", "MATCH_CUT", "HARD_CUT", "SMASH_CUT"})
#: with a 2 s H3 floor (owner 2026-11-23, not live yet): dedicated reaction / insert units are cut short (ep3 rhythm:
#: ~48 % of shots under 2 s) and, at the same credits, twice as many are affordable
SHORT_UNIT_SECONDS = 2.0
SHORT_UNIT_RANGE = (1.5, 2.5)
SHORT_ROLES = frozenset({REACTION_ROLE, "INSERT"})
#: Short-drama research report (intern, 8 benchmark series; owner 2026-12-03 「研报那几条现在就加进去吧」).  Recorded
#: numbers and framing preferences only -- no gate, no added shot, no added credit.
#: information-change beats: reveal, threat (ATTACK), deal / payoff, reversal (TURN) -- the person the information
#: lands on gets a reaction (speaker finishes the whole line -> cut to the listener)
INFO_CHANGE_ROLES = frozenset({"REVEAL", "ATTACK", "PAYOFF", "TURN"})
#: reaction shots in the benchmark: 11-38 % of the shots; outside 15-35 % is an advisory
REACTION_SHARE_RANGE = (0.15, 0.35)
#: English lines (intern's ReelShort EP01 breakdown, 2026-12-07: listener / reaction shots are 35-43 % of the
#: runtime in the English samples): target 30-45 % when ``dialogue_language`` is en.  On en contracts the share also
#: counts a speaking shot whose listener's authored reaction plays on a visible face (a two-shot), any reply that
#: opens on its listener's authored lead-in reaction is a reaction cut (not only after an information-change beat),
#: and the 9:16 coverage mix turns more lines with an in-frame listener reaction into two-shots.  Framing and records
#: only: no gate, no added shot, no added credit.
REACTION_SHARE_RANGE_EN = (0.30, 0.45)
#: a writer's prop / hand close-up (``#插入``) next to an information-change beat (物证特写: ring, coin, document,
#: token) is framed CLOSE_UP and exempt from the silent-unit / insert-cap advisories, up to this many per episode
EVIDENCE_INSERT_MAX = 2
#: purposeful silence: share of the cut without dialogue (benchmark EP01: 17-48 %); outside 15-30 % is an advisory
NO_DIALOGUE_SHARE_RANGE = (0.15, 0.30)

# Coverage mix (owner 2026-12-04, 0899 E24, a film-school note: 「对话的时候正反打镜头太单调了，偶尔也可以是双人
# 镜头」).  E24 S01 ran six one-face shots in a row (speaker + a back-of-head sliver, alternating) -- on a phone an
# over-the-shoulder listener reads as a single.  On 9:16 the director breaks every run of more than
# COVERAGE_ONE_FACE_RUN_MAX one-face shots with a two-shot and gives every dialogue scene of >= 4 lines at least one
# two-face framing.  A speaking two-shot shows the listener's face in profile, the lips closed (lab 2026-12-04,
# 对话镜头多样化); the prompt names the one speaker and the listener's closed lips.  Recorded as coverage_variety;
# no gate, no added shot, no added credit.
COVERAGE_ONE_FACE_RUN_MAX = 3
#: English lines: one extra listener two-shot per this many lines of a scene (only lines with an authored reaction)
EN_LISTENER_TWO_SHOT_PER_LINES = 4
COVERAGE_DIALOGUE_SCENE_LINES = 4
#: the speaking two-shot's listener: face in profile toward the speaker, lips closed (h3_scene_chunk renders it)
TWO_SHOT_LISTENER = "PROFILE_LISTENER"


def unit_min_seconds() -> int:
    """The shortest H3 unit (tools/h3_limits.py: NALU_H3_MIN_UNIT_SECONDS > configs/H3_LIMITS_V1.json > 4)."""
    try:
        try:
            from tools import h3_limits as _limits  # noqa: PLC0415
        except ModuleNotFoundError:
            sys.path.append(str(Path(__file__).resolve().parents[4] / "tools"))
            import h3_limits as _limits  # type: ignore  # noqa: PLC0415
        return _limits.min_unit_seconds()
    except Exception:  # noqa: BLE001 -- the historical floor
        return int(UNIT_MIN_SECONDS)


def dedicated_reaction_max(min_seconds: int | None = None) -> int:
    """3 per episode at the 4 s floor (owner's cheap rule); the same credits buy proportionally more short units."""
    floor = unit_min_seconds() if min_seconds is None else min_seconds
    return DEDICATED_REACTION_MAX if floor >= 4 else DEDICATED_REACTION_MAX * 4 // max(1, floor)
UNIT_HARD_MAX_SECONDS = 15.0    # tools/speaking_unit_duration.GROUP_HARD_MAX_SECONDS
TWO_PERSON_UNIT_MAX_SECONDS = 12.0
LISTENER_IN_FRAME_TARGET = 0.40
#: the listener framing the pass writes (tools/h3_provider_prompt_renderer.is_ots_visibility)
OTS_LISTENER = "OTS_LISTENER"
SOFT_PROFILE = "SOFT_PROFILE"
PUSH_MARK = "bili_slow_push_in"
PUSH_MOTIVE_ZH = "缓慢推近约10%（动机：本场最难的一句）"
PUSH_MOTIVATION = "动机：本场最难的一句 -- slow push-in, about 10 % closer over the shot"
PUSH_END_SUFFIX = " The slow push-in ends about 10 % closer."

#: one continuous small action may run while a line is spoken (C-03 relaxed under BILI_V1)
SMALL_ACTION = re.compile(
    r"拿着|握着|捏着|端着|攥着|抱着|吃|嚼|啃|喝|抿|嗑|剥|搓手|搓着手|推眼镜|扶眼镜|推了推眼镜|摘下?墨镜|戴上?墨镜|转着|"
    r"把玩|摩挲|揉脖子|揉着脖子|摸后颈|擦泪|抹泪|擦眼泪|掰手指|掰着手指|数手指|扇着|摇着扇|绕着头发|"
    r"\b(?:hold(?:s|ing)?|eat(?:s|ing)?|chew(?:s|ing)?|munch(?:es|ing)?|sip(?:s|ping)?|nibbl(?:e|es|ing)|"
    r"rub(?:s|bing)? (?:his|her|their) hands|adjust(?:s|ing)? (?:his|her|their)? ?(?:sun)?glasses|"
    r"push(?:es|ing)? up (?:his|her|their) glasses|turn(?:s|ing)? (?:the|a|his|her) (?:token|coin|ring|cup)|"
    r"twirl(?:s|ing)?|spin(?:s|ning)? (?:the|a|his|her)|toy(?:s|ing)? with|fiddl(?:e|es|ing) with|"
    r"rub(?:s|bing)? (?:the back of )?(?:his|her|their) neck|wip(?:e|es|ing) (?:away )?(?:his|her|their)? ?tears|"
    r"count(?:s|ing)? on (?:his|her|their) fingers|fan(?:s|ning)? (?:himself|herself))\b",
    re.IGNORECASE)
#: a large action gets its own shot (C-03 kept for these)
LARGE_ACTION = re.compile(
    r"走进|走向|走到|进门|闯|冲|扑|跑|奔|抓住|揪住|推开|推倒|甩开|撞|打|踢|扇了?一?耳光|拔剑|跪下|站起身|转身离开|"
    r"\b(?:enter(?:s|ing)?|walk(?:s|ing)?|strid(?:e|es|ing)|run(?:s|ning)?|rush(?:es|ing)?|lung(?:e|es|ing)|"
    r"grab(?:s|bing)?|shov(?:e|es|ing)|slap(?:s|ping)?|punch(?:es|ing)?|kick(?:s|ing)?|tackl(?:e|es|ing)|"
    r"draw(?:s|ing)? (?:a|his|her|the) (?:sword|blade|gun)|kneel(?:s|ing)?|storm(?:s|ing)? (?:in|out|off))\b",
    re.IGNORECASE)
#: a listener declared with one of these is a second sharp front face: the director turns it into an OTS figure;
#: any other declared value (OTS / back / profile / bust / off-screen ...) is the writer's choice and is kept
_FRONT_FACE = frozenset({"FRONT_FACE_VISIBLE", "FRONT_FACE", "FACE_VISIBLE", "VISIBLE", "FULL_FACE",
                         "VISIBLE_PER_FRAME_CONTENT", "VISIBLE_AND_IDENTITY_LOCKED"})


# --------------------------------------------------------------------------- small readers
def _clean(value: Any) -> str:
    return str(value or "").strip()


def _num(value: Any) -> float:
    try:
        return float(value)
    except (TypeError, ValueError):
        return 0.0


def _spec(shot: dict[str, Any]) -> dict[str, Any]:
    spec = shot.get("prompt_spec")
    return spec if isinstance(spec, dict) else {}


def _action(shot: dict[str, Any]) -> dict[str, Any]:
    action = _spec(shot).get("action")
    return action if isinstance(action, dict) else {}


def _role(shot: dict[str, Any]) -> dict[str, Any]:
    role = _spec(shot).get("role_semantic_disambiguation")
    return role if isinstance(role, dict) else {}


def beat_role(shot: dict[str, Any]) -> str:
    return _clean(_spec(shot).get("beat_role") or shot.get("beat_role")).upper()


def dialogue_text(shot: dict[str, Any]) -> str:
    value = _spec(shot).get("dialogue")
    if value in (None, "", []):
        value = shot.get("dialogue")
    if isinstance(value, list):
        return " ".join(_clean(row.get("text") if isinstance(row, dict) else row) for row in value).strip()
    return _clean(value)


def speaking(shot: dict[str, Any]) -> bool:
    text = dialogue_text(shot)
    if not text:
        return False
    _name, sep, line = text.partition("：")
    return bool((line if sep else text).strip())


def speaker_id(shot: dict[str, Any]) -> str:
    role = _role(shot)
    return _clean(role.get("dialogue_speaker_id") or role.get("lip_owner_id"))


def listener_id(shot: dict[str, Any]) -> str:
    return _clean(_role(shot).get("dialogue_listener_id"))


def _text_of(value: Any) -> str:
    if isinstance(value, dict):
        return " ".join(_text_of(v) for v in value.values()).strip()
    if isinstance(value, list):
        return " ".join(_text_of(v) for v in value).strip()
    return _clean(value)


def listener_reaction(shot: dict[str, Any]) -> str:
    action = _action(shot)
    return _text_of(action.get("listener_reaction_en") or action.get("listener_reaction"))


def lead_in_reaction(shot: dict[str, Any]) -> str:
    action = _action(shot)
    return _text_of(action.get("lead_in_reaction_en") or action.get("lead_in_reaction"))


def _offscreen(row: dict[str, Any], presence: dict[str, Any]) -> bool:
    cid = _clean(row.get("character_id") or row.get("character"))
    face = _clean(row.get("face_visibility")).upper()
    return face.startswith("OFFSCREEN") or "VOICE" in face or _clean(presence.get(cid)).upper().startswith("OFFSCREEN")


def visible_cast(shot: dict[str, Any]) -> list[str]:
    """Characters physically in frame (an OTS / back / soft-profile listener counts; an off-screen voice does not)."""
    presence = _role(shot).get("entity_presence") or {}
    out: list[str] = []
    for row in _spec(shot).get("cast") or []:
        if not isinstance(row, dict):
            continue
        cid = _clean(row.get("character_id") or row.get("character"))
        if cid and not _offscreen(row, presence if isinstance(presence, dict) else {}) and cid not in out:
            out.append(cid)
    return out


def _cast_row(shot: dict[str, Any], cid: str) -> dict[str, Any] | None:
    for row in _spec(shot).get("cast") or []:
        if isinstance(row, dict) and _clean(row.get("character_id") or row.get("character")) == cid:
            return row
    return None


def action_class(shot: dict[str, Any]) -> str:
    """SMALL_CONTINUOUS (may run while speaking) | LARGE (own shot) | NONE."""
    action = _action(shot)
    text = " ".join(_clean(action.get(k)) for k in ("primary_action", "business_en", "body_action")
                    if not isinstance(action.get(k), (dict, list)))
    if LARGE_ACTION.search(text):
        return "LARGE"
    if SMALL_ACTION.search(text):
        return "SMALL_CONTINUOUS"
    return "NONE"


def _hardest(shot: dict[str, Any]) -> bool:
    return bool(_spec(shot).get("hardest_line") or shot.get("hardest_line"))


def texture_single(shot: dict[str, Any]) -> bool:
    """A line whose writer tagged 声=哭腔 (vocal_texture.py, lab 2026-12-04): it plays on its own face -- a single, ahead
    of the 9:16 coverage mix (a sob inside a two-person framing did not read in #432's lab)."""
    perf = _action(shot).get("performance")
    tex = perf.get("vocal_texture") if isinstance(perf, dict) else None
    return speaking(shot) and isinstance(tex, dict) and bool(tex.get("single"))


def _object_first(shot: dict[str, Any]) -> bool:
    return bool(_spec(shot).get("object_first") or shot.get("object_first"))


def _camera_plan(shot: dict[str, Any]) -> dict[str, Any]:
    plan = _spec(shot).get("camera_plan")
    return plan if isinstance(plan, dict) else {}


def _locked(plan: dict[str, Any]) -> bool:
    return _clean(plan.get("motion_family") or "LOCKED").upper() in {"LOCKED", "STATIC"}


def is_push_in(plan: dict[str, Any] | None) -> bool:
    """A director-placed BILI_V1 slow push-in (renderer, S7 push-in compensation and the camera gates read it)."""
    return bool((plan or {}).get(PUSH_MARK))


def _scenes(shots: list[dict[str, Any]]) -> list[tuple[str, list[int]]]:
    order: list[str] = []
    rows: dict[str, list[int]] = {}
    for i, shot in enumerate(shots):
        sid = _clean(shot.get("scene_id")) or "SCENE"
        if sid not in rows:
            order.append(sid)
            rows[sid] = []
        rows[sid].append(i)
    return [(sid, rows[sid]) for sid in order]


#: the entry state of a person this pass puts on screen who is not the shot's actor -- the standby contract the
#: v4 adapter gives non-performing cast and the keyframe builder exempts from its motion-word scan.
ADDED_CAST_ENTRY_STATE = "保持已声明站位与出入画状态，闭口，不执行主动作，不接管其他实体动作"


def _mark_added_visible(role: dict[str, Any], cid: str) -> None:
    """A director-added listener is visible, so it needs an entry state as well as a presence mark: the keyframe
    builder refuses a multi-person frame whose visible participant has none (0899 E25 S5 2026-12-03,
    ENTITY_ENTRY_STATE_REQUIRED:CHAR-LAODING on a master-added cast member)."""
    if not isinstance(role.get("entity_presence"), dict):
        return
    role["entity_presence"].setdefault(cid, "VISIBLE_AND_IDENTITY_LOCKED")
    for key in ("entity_entry_states", "entity_states"):
        if isinstance(role.get(key), dict):
            role[key].setdefault(cid, ADDED_CAST_ENTRY_STATE)


def _added_cast_row(contract: dict[str, Any], cid: str, shot: dict[str, Any], face: str,
                    **extra: Any) -> dict[str, Any]:
    """A cast row this pass adds (master / OTS listener) built like an authored one (h3_scene_chunk.cast_row_for:
    the character's nearest authored row -- life_state, wardrobe -- else the entity; 0899 E22 S1 2026-12-01)."""
    try:
        try:
            from tools import h3_scene_chunk as _hc  # noqa: PLC0415
        except ModuleNotFoundError:  # pragma: no cover - flat sys.path deployments
            import h3_scene_chunk as _hc  # type: ignore  # noqa: PLC0415
        return _hc.cast_row_for(contract.get("shots") or [], cid, shot,
                                entities=contract.get("character_entities") or [],
                                name=_name_of(contract, cid, shot), face_visibility=face, director_added=True,
                                **extra)
    except Exception:  # noqa: BLE001 - the minimal row with the gate-required life_state
        return {"character": _name_of(contract, cid, shot), "character_id": cid, "life_state": "alive",
                "face_visibility": face, "director_added": True, "first_frame_visible": True, **extra}


def _name_of(contract: dict[str, Any], cid: str, shot: dict[str, Any]) -> str:
    role = _role(shot)
    if _clean(role.get("dialogue_listener_id")) == cid and _clean(role.get("dialogue_listener")):
        return _clean(role.get("dialogue_listener"))
    for row in contract.get("character_entities") or []:
        if isinstance(row, dict) and _clean(row.get("character_id") or row.get("entity_id")) == cid:
            return _clean(row.get("canonical_name") or row.get("name") or cid)
    return cid


# --------------------------------------------------------------------------- content guard
def _props(value: Any) -> Any:
    return value if isinstance(value, (list, dict)) else []


def content_fingerprint(contract: dict[str, Any]) -> str:
    """sha256 of what the director may never change: shot order, dialogue, action text, reaction text, props."""
    rows = []
    for shot in (contract or {}).get("shots") or []:
        if not isinstance(shot, dict):
            continue
        action = _action(shot)
        rows.append({
            "shot_id": _clean(shot.get("shot_id")),
            "dialogue": _spec(shot).get("dialogue", shot.get("dialogue")),
            "action": {k: action.get(k) for k in ("primary_action", "business_en", "body_action", "listener_reaction",
                                                  "listener_reaction_en", "lead_in_reaction", "lead_in_reaction_en")},
            "props": _props(_spec(shot).get("props")),
            "shot_props": _props(shot.get("props")),
        })
    payload = {"shots": rows, "props": _props((contract or {}).get("props"))}
    return hashlib.sha256(json.dumps(payload, ensure_ascii=False, sort_keys=True).encode("utf-8")).hexdigest()


def content_failures(before: dict[str, Any], after: dict[str, Any]) -> list[str]:
    """INTEGRITY: ``DIRECTOR_CHANGED_CONTENT`` when L3 content differs (never admitted)."""
    return [] if content_fingerprint(before) == content_fingerprint(after) else ["DIRECTOR_CHANGED_CONTENT"]


# --------------------------------------------------------------------------- measurements (any profile)
def _reactor_acts(shot: dict[str, Any], reactor: str) -> bool:
    """An authored (screenplay) action line whose subject is the reacting character, who is in frame."""
    action = _action(shot)
    sources = action.get("field_sources") if isinstance(action.get("field_sources"), dict) else {}
    authored = _clean(sources.get("primary_action") or action.get("source")).lower() == "screenplay"
    if not authored or reactor not in visible_cast(shot):
        return False
    if _clean(action.get("subject_id") or action.get("initiator_entity_id")) == reactor:
        return True
    row = _cast_row(shot, reactor) or {}
    name = _clean(row.get("character"))
    return bool(name) and name != reactor and name in _clean(action.get("primary_action"))


def _exchange_beat(shot: dict[str, Any], reactor: str) -> bool:
    """A silent fight beat (``action.action_beat``, ACTION_BEATS_V1) that frames two people, the reactor among them --
    or a silent contact whose receiver is in the frame: a person of the cast, or a registered creature among the
    shot's props (CREATURE_ROLE_V1, Mac line L01 E02 2026-12-09: the sword on the gate monster's leg, the tail on
    白桃, the roar on the three disciples were each asked for a reaction shot after the blow)."""
    if speaking(shot):
        return False
    action = _action(shot)
    cast = visible_cast(shot)
    if isinstance(action.get("action_beat"), dict) and len(cast) >= 2 and (not reactor or reactor in cast):
        return True
    target = _clean(action.get("target_entity_id"))
    initiator = _clean(action.get("initiator_entity_id") or action.get("subject_id"))
    if _clean(action.get("interaction_mode")).upper() != "CONTACT" or not target or target == initiator:
        return False
    creatures = {_clean(p.get("prop_id") or p.get("entity_id")) for p in _spec(shot).get("props") or []
                 if isinstance(p, dict) and (_clean(p.get("kind")).upper() in {"CREATURE", "ANIMAL"}
                                             or _clean(p.get("prop_id") or p.get("entity_id")) == target)}
    return target in cast or (target.startswith("PROP-") and target in creatures)


def reaction_coverage(contract: dict[str, Any]) -> dict[str, Any]:
    """The owner's cheap reaction rule, measured.  ``uncovered``: trigger shots with no reaction (a/b/c);
    ``dedicated``: silent ``beat_role: REACTION`` shots; ``misplaced``: dedicated ones not after a
    REVEAL / TURN / ENDING beat and not part of the episode's last shots."""
    shots = [s for s in (contract or {}).get("shots") or [] if isinstance(s, dict)]
    floor = unit_min_seconds()
    short = floor <= 2  # 2 s units: a dedicated reaction may follow any trigger beat
    covered: dict[str, str] = {}
    uncovered: list[str] = []
    dedicated: list[str] = []
    misplaced: list[str] = []
    tail_from = len(shots)
    while tail_from > 0 and not speaking(shots[tail_from - 1]):
        tail_from -= 1
    for i, shot in enumerate(shots):
        sid = _clean(shot.get("shot_id")) or f"SHOT-{i + 1}"
        if beat_role(shot) == REACTION_ROLE and not speaking(shot):
            dedicated.append(sid)
            run_start = i
            while run_start > 0 and beat_role(shots[run_start - 1]) == REACTION_ROLE and not speaking(shots[run_start - 1]):
                run_start -= 1
            prev = beat_role(shots[run_start - 1]) if run_start else ""
            allowed = DEDICATED_ALLOWED_AFTER | (TRIGGER_ROLES if short else frozenset())
            if prev not in allowed and i < tail_from:
                misplaced.append(sid)
        if beat_role(shot) not in TRIGGER_ROLES:
            continue
        reactor = listener_id(shot)
        nxt = shots[i + 1] if i + 1 < len(shots) else None
        if listener_reaction(shot) and len(visible_cast(shot)) >= 2:
            covered[sid] = "A_IN_FRAME"
        elif _exchange_beat(shot, reactor):
            # a fight beat framing both fighters: the blow lands on a body in frame, the next beat is the answer
            # (Mac line L02 E02 2026-12-08: six duel beats were asked for reaction shots between the blows)
            covered[sid] = "D_EXCHANGE"
        elif reactor and any(s is not None and _reactor_acts(s, reactor) for s in (shot, nxt)):
            covered[sid] = "A_IN_FRAME"    # the screenplay's own action line for the reactor (e.g. 他低低笑了一声)
        elif nxt is not None and listener_reaction(nxt) and len(visible_cast(nxt)) >= 2 and not speaking(nxt):
            covered[sid] = "A_IN_FRAME"
        elif (nxt is not None and speaking(nxt) and lead_in_reaction(nxt)
              and (not reactor or not speaker_id(nxt) or speaker_id(nxt) == reactor)):
            covered[sid] = "B_LEAD_IN"
        elif nxt is not None and speaking(nxt) and reactor and speaker_id(nxt) == reactor:
            covered[sid] = "B_NEXT_LINE"   # the reactor's own reply opens on his face (cheap rule b)
        elif nxt is not None and beat_role(nxt) == REACTION_ROLE and not speaking(nxt):
            covered[sid] = "C_DEDICATED"
        else:
            uncovered.append(sid)
    return {"triggers": len(covered) + len(uncovered), "covered": covered, "uncovered": uncovered,
            "dedicated": dedicated, "dedicated_count": len(dedicated), "dedicated_max": dedicated_reaction_max(floor),
            "misplaced_dedicated": misplaced}


def music_passages(contract: dict[str, Any]) -> dict[str, Any]:
    """Runs of ``beat_role: MUSIC_PASSAGE`` shots: at most one per episode, silent, <= 8 s."""
    shots = [s for s in (contract or {}).get("shots") or [] if isinstance(s, dict)]
    runs: list[dict[str, Any]] = []
    current: dict[str, Any] | None = None
    for shot in shots:
        if beat_role(shot) == MUSIC_PASSAGE_ROLE:
            if current is None:
                current = {"shots": [], "seconds": 0.0, "spoken": []}
                runs.append(current)
            current["shots"].append(_clean(shot.get("shot_id")))
            current["seconds"] = round(current["seconds"] + _num(shot.get("target_seconds")), 3)
            if speaking(shot):
                current["spoken"].append(_clean(shot.get("shot_id")))
        else:
            current = None
    codes: list[str] = []
    if len(runs) > MUSIC_PASSAGES_MAX:
        codes.append(f"MUSIC_PASSAGES_OVER:{len(runs)}>{MUSIC_PASSAGES_MAX}")
    for run in runs:
        if run["seconds"] > MUSIC_PASSAGE_SECONDS_MAX + 1e-9:
            codes.append(f"MUSIC_PASSAGE_TOO_LONG:{run['shots'][0]}:{run['seconds']:g}>{MUSIC_PASSAGE_SECONDS_MAX:g}")
        for sid in run["spoken"]:
            codes.append(f"MUSIC_PASSAGE_HAS_DIALOGUE:{sid}")
    return {"runs": runs, "codes": codes}


def english(contract: Any) -> bool:
    """True when the contract's spoken lines are English (``dialogue_language`` en / en-US ...) or another Western
    word language (es / es-ES, 2026-12-14): the Western short-drama reaction grammar applies to both."""
    lang = _clean((contract or {}).get("dialogue_language") if isinstance(contract, dict) else "").lower()
    return any(lang == code or lang.startswith(code + "-") or lang.startswith(code + "_") for code in ("en", "es"))


def reaction_share_range(contract: Any) -> tuple[float, float]:
    """The reaction-shot share target: 30-45 % on English lines, else 15-35 %."""
    return REACTION_SHARE_RANGE_EN if english(contract) else REACTION_SHARE_RANGE


def _listener_face_reaction(shot: dict[str, Any]) -> bool:
    """A speaking shot whose listener's authored reaction plays on a visible face (two-shot / group), not a sliver."""
    return speaking(shot) and bool(listener_reaction(shot)) and render_kind(shot) in ("TWO", "GROUP")


def info_beat_reactions(contract: dict[str, Any], evidence: Any = ()) -> dict[str, Any]:
    """Research report (2026-12-03): at every information-change beat the person it lands on reacts, ideally after
    the speaker's whole line (cut to the listener).  Per beat: ``CUT_TO_LISTENER`` (the reactor's next shot opens on
    an authored lead-in reaction, or a dedicated reaction close-up follows), ``IN_FRAME`` (the reaction plays in the
    two-shot during the line, or the reactor's own action line), ``NEXT_LINE`` (the reactor answers at once, no
    reaction beat) or ``NONE``.  ``share``: reaction shots / all shots (dedicated reaction close-ups, lead-in
    reactions, in-frame reactions on an information-change beat).  Measurement only."""
    shots = [s for s in (contract or {}).get("shots") or [] if isinstance(s, dict)]
    beats: dict[str, dict[str, str]] = {}
    reaction_shots: set[int] = set()
    en = english(contract)
    for i, shot in enumerate(shots):
        if beat_role(shot) == REACTION_ROLE and not speaking(shot):
            reaction_shots.add(i)
        if speaking(shot) and lead_in_reaction(shot):
            reaction_shots.add(i)
        if en and _listener_face_reaction(shot):
            reaction_shots.add(i)  # English: a listener shot (the reaction reads on a face during the line)
    for i, shot in enumerate(shots):
        if beat_role(shot) not in INFO_CHANGE_ROLES:
            continue
        sid = _clean(shot.get("shot_id")) or f"SHOT-{i + 1}"
        reactor = listener_id(shot)
        nxt = shots[i + 1] if i + 1 < len(shots) else None
        same = nxt is not None and _clean(nxt.get("scene_id")) == _clean(shot.get("scene_id"))
        if same and ((beat_role(nxt) == REACTION_ROLE and not speaking(nxt)) or (
                speaking(nxt) and lead_in_reaction(nxt) and (not reactor or speaker_id(nxt) in ("", reactor)))):
            mode = "CUT_TO_LISTENER"
        elif same and _clean(nxt.get("shot_id")) in evidence and i + 2 < len(shots) and speaking(shots[i + 2]) \
                and lead_in_reaction(shots[i + 2]):
            mode = "CUT_TO_LISTENER"  # beat -> the evidence close-up -> the reactor's face
        elif (listener_reaction(shot) and len(visible_cast(shot)) >= 2) or (
                reactor and any(s is not None and _reactor_acts(s, reactor) for s in (shot, nxt if same else None))):
            mode = "IN_FRAME"
            reaction_shots.add(i)
        elif same and speaking(nxt) and reactor and speaker_id(nxt) == reactor:
            mode = "NEXT_LINE"
        else:
            mode = "NONE"
        beats[sid] = {"mode": mode, "reactor": reactor, "role": beat_role(shot)}
    share = round(len(reaction_shots) / len(shots), 3) if shots else 0.0
    return {"beats": beats, "reaction_shots": len(reaction_shots), "shots": len(shots), "share": share,
            "share_target": list(reaction_share_range(contract)),
            "cut_to_listener": sum(1 for b in beats.values() if b["mode"] == "CUT_TO_LISTENER"),
            "without_reaction": [sid for sid, b in beats.items() if b["mode"] == "NONE"]}


def _scene_chunk_module() -> Any:
    try:
        try:
            from tools import h3_scene_chunk as _hc  # noqa: PLC0415
        except ModuleNotFoundError:
            sys.path.append(str(Path(__file__).resolve().parents[4] / "tools"))
            import h3_scene_chunk as _hc  # type: ignore  # noqa: PLC0415
        return _hc
    except Exception:  # noqa: BLE001 -- the metric is optional
        return None


def no_dialogue_share(contract: dict[str, Any]) -> dict[str, Any]:
    """Purposeful silence (research report 2026-12-03): the share of the cut in which nobody speaks, from the shots'
    natural in-cut times (tools/h3_scene_chunk: line + pad, lead-in reaction, entrance, insert, silent beat) minus the
    estimated speech and the 0.5 s line pad.  An estimate for the record, never a gate."""
    hc = _scene_chunk_module()
    shots = [s for s in (contract or {}).get("shots") or [] if isinstance(s, dict)]
    if hc is None or not shots:
        return {"share": None}
    language = _clean((contract or {}).get("dialogue_language")) or "zh"
    total = silent = 0.0
    try:
        for shot in shots:
            seconds = float(hc.natural_shot_seconds(shot, language))
            line = hc.shot_dialogue(shot)
            speech = float(hc.estimated_speech_seconds(hc.spoken_text(line), language)) if line else 0.0
            pad = float(hc.LINE_PAD_SECONDS) if line else 0.0
            total += seconds
            silent += max(0.0, seconds - speech - pad)
    except Exception:  # noqa: BLE001
        return {"share": None}
    return {"share": round(silent / total, 3) if total else None, "silent_seconds": round(silent, 1),
            "estimated_seconds": round(total, 1), "target": list(NO_DIALOGUE_SHARE_RANGE)}


#: what the viewer sees on a phone: a back-of-head / soft-profile listener is a sliver at the frame edge, so an
#: over-the-shoulder shot reads as a single (owner 2026-12-04, 0899 E24: 「正反打镜头太单调」)
_EDGE_LISTENER = re.compile(r"BACK|OTS|SOFT_PROFILE|_ONLY$|FACE_OUT")
ONE_FACE_KINDS = frozenset({"SINGLE", "OTS"})


def render_kind(shot: dict[str, Any]) -> str:
    """INSERT (no face: a prop / point-of-view insert) | SINGLE | OTS (one face + an edge listener) | TWO (two
    faces) | GROUP (three or more faces)."""
    key = _continuity(shot).get("key_moment") if isinstance(_continuity(shot).get("key_moment"), dict) else {}
    if key.get("role") == "POV_INSERT":
        return "INSERT"
    vis = visible_cast(shot)
    faces = [c for c in vis if not _EDGE_LISTENER.search(_clean((_cast_row(shot, c) or {}).get("face_visibility"))
                                                         .upper())]
    if not faces:
        return "INSERT"
    if len(faces) >= 3:
        return "GROUP"
    if len(faces) == 2:
        return "TWO"
    return "OTS" if len(vis) >= 2 else "SINGLE"


def _one_face_runs(kinds: list[str]) -> list[tuple[int, int]]:
    """[(start, length)] of the maximal runs of consecutive one-face shots."""
    runs: list[tuple[int, int]] = []
    start = None
    for k, kind in enumerate(kinds + ["END"]):
        if kind in ONE_FACE_KINDS:
            start = k if start is None else start
        elif start is not None:
            runs.append((start, k - start))
            start = None
    return runs


def coverage_variety(contract: dict[str, Any]) -> dict[str, Any]:
    """Recorded only (no gate): per multi-person scene the shot-type sequence (S single, O over-the-shoulder,
    T two-shot, G group, I insert), its speaking lines, the longest run of one-face shots (S / O: shot / reverse
    shot) and the two-face framings (T / G); the episode's longest run and the scenes over the run cap."""
    shots = [s for s in (contract or {}).get("shots") or [] if isinstance(s, dict)]
    letter = {"SINGLE": "S", "OTS": "O", "TWO": "T", "GROUP": "G", "INSERT": "I"}
    scenes: dict[str, Any] = {}
    for scene_id, idx in _scenes(shots):
        people: set[str] = set()
        for i in idx:
            people |= set(visible_cast(shots[i]))
        if len(people) < 2:
            continue
        kinds = [render_kind(shots[i]) for i in idx]
        runs = _one_face_runs(kinds)
        scenes[scene_id] = {"sequence": "".join(letter[k] for k in kinds),
                            "lines": sum(1 for i in idx if speaking(shots[i])),
                            "longest_one_face_run": max((n for _, n in runs), default=0),
                            "two_face": sum(1 for k in kinds if k in ("TWO", "GROUP")),
                            "speaking_two_face": sum(1 for i, k in zip(idx, kinds)
                                                     if k in ("TWO", "GROUP") and speaking(shots[i]))}
    longest = max((row["longest_one_face_run"] for row in scenes.values()), default=0)
    return {"scenes": scenes, "longest_one_face_run": longest, "run_max": COVERAGE_ONE_FACE_RUN_MAX,
            "scenes_over_run": sorted(s for s, r in scenes.items() if r["longest_one_face_run"]
                                      > COVERAGE_ONE_FACE_RUN_MAX),
            "dialogue_scenes_without_two_face": sorted(
                s for s, r in scenes.items() if r["lines"] >= COVERAGE_DIALOGUE_SCENE_LINES and not r["two_face"])}


def coverage_metrics(contract: dict[str, Any]) -> dict[str, Any]:
    shots = [s for s in (contract or {}).get("shots") or [] if isinstance(s, dict)]
    dialogue_s = sum(_num(s.get("target_seconds")) for s in shots if speaking(s))
    in_frame_s = sum(_num(s.get("target_seconds")) for s in shots if speaking(s) and len(visible_cast(s)) >= 2)
    pushes: dict[str, int] = {}
    for shot in shots:
        if is_push_in(_camera_plan(shot)):
            sid = _clean(shot.get("scene_id")) or "SCENE"
            pushes[sid] = pushes.get(sid, 0) + 1
    return {"dialogue_seconds": round(dialogue_s, 3),
            "listener_in_frame_seconds": round(in_frame_s, 3),
            "listener_in_frame_share": round(in_frame_s / dialogue_s, 3) if dialogue_s else 0.0,
            "listener_in_frame_target": LISTENER_IN_FRAME_TARGET,
            "push_ins_per_scene": pushes}


# --------------------------------------------------------------------------- the pass
def _apply_listener(contract: dict[str, Any], shot: dict[str, Any], scene_people: set[str],
                    applied: list[str]) -> str:
    """Speaker to camera, listener in frame from behind (OTS) -- the default dialogue coverage."""
    if not speaking(shot) or len(scene_people) < 2:
        return "SINGLE_PERSON_SCENE" if speaking(shot) else ""
    who, lid = speaker_id(shot), listener_id(shot)
    if not lid or lid == who or lid not in scene_people:
        return "NO_LISTENER_DECLARED"
    sid = _clean(shot.get("shot_id"))
    row = _cast_row(shot, lid)
    if row is not None:
        face = _clean(row.get("face_visibility")).upper()
        prior = _spec(shot).get("director") if isinstance(_spec(shot).get("director"), dict) else {}
        if face == OTS_LISTENER and prior.get("listener_framing") == OTS_LISTENER:
            return OTS_LISTENER              # this pass already framed it (idempotent)
        if face and face not in _FRONT_FACE:
            return f"WRITER_{face}"          # the writer chose the listener's framing (OTS, profile, bust): keep it
        row["face_visibility"] = OTS_LISTENER
        applied.append(f"LISTENER_OTS:{sid}:{lid}")
        return OTS_LISTENER
    others = [c for c in visible_cast(shot) if c not in (who, lid)]
    if others or len(visible_cast(shot)) >= 2:
        return "FRAME_FULL"                  # never a third subject (grouping MAX_VISIBLE_SUBJECTS = 2)
    spec = shot.setdefault("prompt_spec", {})
    spec.setdefault("cast", []).append(_added_cast_row(contract, lid, shot, OTS_LISTENER))
    role = spec.get("role_semantic_disambiguation")
    if isinstance(role, dict):
        _mark_added_visible(role, lid)
    if isinstance(shot.get("visible_subject_ids"), list) and lid not in shot["visible_subject_ids"]:
        shot["visible_subject_ids"].append(lid)
    applied.append(f"LISTENER_OTS_ADDED:{sid}:{lid}")
    return OTS_LISTENER


def _apply_push(shot: dict[str, Any], applied: list[str]) -> bool:
    plan = _camera_plan(shot)
    if not plan or not _locked(plan):
        return False
    start = _clean(plan.get("start_framing")) or "The speaker framed for the line."
    end = _clean(plan.get("end_framing")) or start
    original = {k: plan.get(k) for k in ("motion_family", "motion_direction", "end_framing", "motivation")}
    plan.update({"motion_family": "DOLLY", "motion_direction": "PUSH_IN",
                 "end_framing": end if PUSH_END_SUFFIX in end else end + PUSH_END_SUFFIX,
                 "motivation": PUSH_MOTIVATION, PUSH_MARK: True})
    shot["camera"] = PUSH_MOTIVE_ZH
    director = shot["prompt_spec"].setdefault("director", {})
    director["push_in"] = {"original": original, "rule": "one slow push-in per scene, on the writer's hardest line"}
    applied.append(f"PUSH_IN:{_clean(shot.get('shot_id'))}")
    return True


#: camera setup fields a mirrored scene's first shot takes over (tools/speaking_unit_duration.SETUP_FIELDS minus the
#: motion, which stays the director's: locked, or the scene's one push-in)
MIRROR_FIELDS = ("shot_scale", "camera_height", "camera_side", "start_framing")


def _push_neighbour(shots: list[dict[str, Any]], i: int) -> bool:
    """True when the shot before or after ``i`` already pushes in (two adjacent DOLLY:PUSH_IN are rejected)."""
    def pushes(plan: dict[str, Any]) -> bool:
        return is_push_in(plan) or (_clean(plan.get("motion_family")).upper() == "DOLLY"
                                    and _clean(plan.get("motion_direction")).upper() == "PUSH_IN")
    return any(0 <= j < len(shots) and pushes(_camera_plan(shots[j])) for j in (i - 1, i + 1))


def _push_candidates(shots: list[dict[str, Any]], idx: list[int], first: list[int]) -> list[int]:
    """The scene's push candidates in preference order: the chosen target, then the writer-marked hardest lines, the
    TURN lines, the coverage-mix hardest line and the remaining speaking lines longest first; locked shots only."""
    hardest = _hardest_index(shots, idx)
    ordered = list(first) + [i for i in idx if _hardest(shots[i]) and speaking(shots[i])] \
        + [i for i in idx if beat_role(shots[i]) == "TURN" and speaking(shots[i])] \
        + ([hardest] if hardest is not None else []) \
        + sorted((i for i in idx if speaking(shots[i])), key=lambda i: -len(dialogue_text(shots[i])))
    out: list[int] = []
    for i in ordered:
        if i not in out and _camera_plan(shots[i]) and _locked(_camera_plan(shots[i])):
            out.append(i)
    return out


def ledger_hints(contract: dict[str, Any]) -> dict[str, Any] | None:
    """WP6 L4 hooks (craft_ledger.director_hints: object-first entrances, mirrored-scene setups, the zero-cost insert
    alternative), or None when that module is not deployed / fails -- the pass then reads the writer's own
    ``prompt_spec.object_first`` flags and skips mirrors."""
    try:
        import craft_ledger as _cl  # noqa: PLC0415 -- same directory (WP6, PR #329)
        hints = _cl.director_hints(contract)
    except Exception:  # noqa: BLE001 -- optional hook
        return None
    return hints if isinstance(hints, dict) else None


def _apply_mirror(shot: dict[str, Any], hint: dict[str, Any], applied: list[str]) -> bool:
    plan = _camera_plan(shot)
    fields = {k: hint[k] for k in MIRROR_FIELDS if hint.get(k) not in (None, "")}
    # the mirrored scene's framing text names ITS people and room (Mac line L03 E01-S03-01: the conference room's
    # first shot got "Diego, Cousin, Luca on The Vault banquette"); the camera grammar mirrors, the words only when
    # they are set in this shot's own location
    location = _clean((_spec(shot).get("space") or {}).get("location_name"))
    if "start_framing" in fields and not (location and location in _clean(fields["start_framing"])):
        fields.pop("start_framing")
    if not plan or not _locked(plan) or not fields or all(plan.get(k) == v for k, v in fields.items()):
        return False
    original = {k: plan.get(k) for k in fields}
    plan.update(fields)
    if "start_framing" in fields:
        plan["end_framing"] = fields["start_framing"]  # a locked plan keeps identical start / end framing
    shot["prompt_spec"].setdefault("director", {})["mirror_of"] = {"scene": hint.get("mirror_of"), "original": original}
    applied.append(f"MIRROR_SETUP:{_clean(shot.get('shot_id'))}:{hint.get('mirror_of')}")
    return True


def _transition_mode(shot: dict[str, Any]) -> str:
    return _clean(shot.get("incoming_transition_mode")).upper()


def _set_transition(shot: dict[str, Any], mode: str, reason: str) -> None:
    shot["incoming_transition_mode"] = mode
    for holder in (shot, _spec(shot)):
        block = holder.get("internal_transition_authoring")
        if isinstance(block, dict):
            block.update(transition_mode=mode, reason=reason)


def _apply_cuts(shots: list[dict[str, Any]], applied: list[str], advisories: list[str]) -> None:
    """Up to AUTHORED_CUT_MAX authored cuts / reverse angles per episode (minus the writer's own), on the speaking
    shots where the angle change is worth its keyframe: the turn first, then reveals, then payoffs / attacks.  Only a
    continuous shot that changes speaker inside a scene (a reverse angle) is cut; a scene's first shot already is."""
    existing = [i for i in range(1, len(shots)) if _transition_mode(shots[i]) in CUT_MODES
                and _clean(shots[i].get("scene_id")) == _clean(shots[i - 1].get("scene_id"))]
    budget = AUTHORED_CUT_MAX - len(existing)
    candidates = []
    for i in range(1, len(shots)):
        shot, prev = shots[i], shots[i - 1]
        role = beat_role(shot)
        if (role not in CUT_PRIORITY or not speaking(shot) or _transition_mode(shot) in CUT_MODES
                or _clean(shot.get("scene_id")) != _clean(prev.get("scene_id"))
                or _take.held(shot) or (speaking(prev) and speaker_id(prev) == speaker_id(shot))):
            continue
        candidates.append((CUT_PRIORITY[role], i))
    if len(candidates) > max(0, budget):
        advisories.append(f"AUTHORED_CUTS_CAPPED:{len(candidates)}>{max(0, budget)}")
    for _rank, i in sorted(candidates)[:max(0, budget)]:
        shot = shots[i]
        mode = "MOTIVATED_CUT" if beat_role(shot) == "TURN" else "REACTION_CUT"
        _set_transition(shot, mode, f"director: reverse angle on the {beat_role(shot).lower()} line")
        shot.setdefault("prompt_spec", {}).setdefault("director", {})["authored_cut"] = {
            "mode": mode, "rule": f"<= {AUTHORED_CUT_MAX} per episode; each costs one start keyframe"}
        applied.append(f"AUTHORED_CUT:{_clean(shot.get('shot_id'))}:{mode}")


# --------------------------------------------------------------------------- research report craft (2026-12-03)
def reaction_cut_targets(shots: list[dict[str, Any]], *, any_line: bool = False) -> dict[int, tuple[str, str]]:
    """{index: (beat shot id, reactor)} -- the reactor's reply that opens on an authored lead-in reaction right after
    an information-change beat (directly, or after the beat's evidence / point-of-view insert): the cut lands on the
    listener's face after the speaker's whole line, so the grammar frames it on that face.  ``any_line`` (English
    lines, 2026-12-07): after any spoken line, not only an information-change beat."""
    out: dict[int, tuple[str, str]] = {}
    for i, shot in enumerate(shots):
        if beat_role(shot) not in INFO_CHANGE_ROLES and not (any_line and speaking(shot)):
            continue
        scene, reactor = _clean(shot.get("scene_id")), listener_id(shot)
        for j in (i + 1, i + 2):
            if j >= len(shots) or _clean(shots[j].get("scene_id")) != scene:
                break
            if j == i + 2 and beat_role(shots[i + 1]) != "INSERT":
                break
            nxt = shots[j]
            if speaking(nxt):
                who = speaker_id(nxt)
                if lead_in_reaction(nxt) and who and (not reactor or who == reactor):
                    out[j] = (_clean(shot.get("shot_id")), who)
                break
    return out


def evidence_insert_indices(shots: list[dict[str, Any]]) -> list[int]:
    """The writer's prop / hand close-ups (silent ``INSERT`` with a prop, or a ``@关键`` point-of-view insert) next to
    an information-change beat in the same scene, at most EVIDENCE_INSERT_MAX per episode (物证特写)."""
    out: list[int] = []
    for i, shot in enumerate(shots):
        if beat_role(shot) != "INSERT" or speaking(shot):
            continue
        scene = _clean(shot.get("scene_id"))
        near = [shots[k] for k in (i - 1, i + 1) if 0 <= k < len(shots) and _clean(shots[k].get("scene_id")) == scene]
        if not any(beat_role(s) in INFO_CHANGE_ROLES for s in near):
            continue
        key = _continuity(shot).get("key_moment") if isinstance(_continuity(shot).get("key_moment"), dict) else {}
        if not (_spec(shot).get("props") or key.get("role") == "POV_INSERT"):
            continue
        out.append(i)
        if len(out) >= EVIDENCE_INSERT_MAX:
            break
    return out


def _apply_evidence_inserts(shots: list[dict[str, Any]], applied: list[str]) -> set[str]:
    """Frame each evidence insert CLOSE_UP on the hand and the prop (a compiler-scaled one only; a writer-authored
    scale is kept).  Returns their shot ids (exempt from the silent-unit and insert-cap advisories)."""
    ids: set[str] = set()
    for i in evidence_insert_indices(shots):
        shot = shots[i]
        sid = _clean(shot.get("shot_id"))
        ids.add(sid)
        before = _scale(shot)
        props = [_clean(p.get("prop") if isinstance(p, dict) else p) for p in _spec(shot).get("props") or []]
        key = _continuity(shot).get("key_moment") or {}
        note = {"props": [p for p in props if p] or ([key.get("prop")] if key.get("prop") else []),
                "rule": "research report 2026-12-03: key information shown on a hand / prop close-up at the beat",
                "original_scale": before}
        if before not in (CU, "EXTREME_CLOSE_UP") and (_grammar_shot(shot) or not before):
            plan = _camera_plan(shot)
            if plan:
                plan["shot_scale"] = CU
            shot["shot_size"] = CU
            camera = _clean(shot.get("camera"))
            if _SCALE_HEAD.match(camera):
                shot["camera"] = _SCALE_HEAD.sub(CU, camera, count=1)
            note["scale"] = CU
            applied.append(f"EVIDENCE_INSERT:{sid}:{before or '-'}->{CU}")
        shot.setdefault("prompt_spec", {}).setdefault("director", {})["evidence_insert"] = note
    return ids


# --------------------------------------------------------------------------- vertical shot grammar (E27 2026-11-25)
#: E27 (device 1101, 2026-11-25): 29/35 units MEDIUM, 32/35 LOCKED, 33/35 two people in frame -- every scene ran 3-4
#: units of the same framing and read as recitation.  The screenplay compiler stamps the scales it derives
#: (``camera_plan.scale_source``); on those shots the director now mixes sizes for 9:16: the scene's hardest line
#: is the tightest (CU single), dialogue defaults to an MCU (a MEDIUM face is small on a phone), two-person shots
#: (OTS listener / reaction two-shot / silent two-shot) fill the DP9 floor of >= 2 per multi-character scene but
#: are not the default, and no more than GRAMMAR_MAX_RUN consecutive units share size + framing.  The DP9 ceiling
#: (CU+MCU <= 80 %) is kept by turning OTS MCUs into OTS MEDIUMs.  Writer-authored scales are never touched.
SCALE_SOURCE_COMPILER = "screenplay_compile"
GRAMMAR_MAX_RUN = 2
GRAMMAR_GROUP_FLOOR = 2
GRAMMAR_CU_MCU_CEILING = 0.80
#: 16:9 branch (owner 2026-12-02 landscape support; docs/knowledge/LANDSCAPE_16x9_CRAFT_V1.md).  A wide frame holds two
#: faces side by side and a MEDIUM face reads fine, so the grammar leans on the two-person coverage a portrait frame
#: cannot give: dialogue defaults to an over-the-shoulder MCU (shot / reverse shot across one 180-degree line, the
#: speaker's eyeline side from camera_grammar_policy.speaker_gaze_side), the listener's authored reaction plays in a
#: side-by-side two-shot, at least 3 two-person units per multi-character scene, and CU+MCU stays <= 65 % (more
#: MEDIUMs).  The hardest line is still the tightest single.  Same option set, no new gate.
LANDSCAPE_GROUP_FLOOR = 3
LANDSCAPE_CU_MCU_CEILING = 0.65
CU, MCU, MS = "CLOSE_UP", "MEDIUM_CLOSE_UP", "MEDIUM"
_CU_MCU = frozenset({CU, MCU})
_REMOVABLE_LISTENER = frozenset({"BACK_AND_SHOULDERS_ONLY", OTS_LISTENER})
_PARTIAL_FACE = re.compile(r"BACK|OTS|SOFT_PROFILE|_ONLY$|FACE_OUT")
_OTS_CLAUSE = re.compile(r"，[^，；]*?的后脑与肩在前景虚化")
_SCALE_HEAD = re.compile(r"^(?:CLOSE_UP|MEDIUM_CLOSE_UP|MEDIUM_WIDE|MEDIUM|WIDE|EXTREME_CLOSE_UP)")


def _grammar_shot(shot: dict[str, Any]) -> bool:
    return _clean(_camera_plan(shot).get("scale_source")) == SCALE_SOURCE_COMPILER


def _scale(shot: dict[str, Any]) -> str:
    return _clean(_camera_plan(shot).get("shot_scale") or shot.get("shot_size")).upper()


def _frame_kind(shot: dict[str, Any]) -> str:
    """SINGLE | OTS (one face + a back-of-head listener) | TWO (two faces) | GROUP (3+ in frame)."""
    vis = visible_cast(shot)
    if len(vis) <= 1:
        return "SINGLE"
    if len(vis) >= 3:
        return "GROUP"
    faces = [c for c in vis if not _PARTIAL_FACE.search(_clean((_cast_row(shot, c) or {}).get("face_visibility")).upper())]
    return "TWO" if len(faces) >= 2 else "OTS"


def _named_in_text(shot: dict[str, Any], cid: str) -> bool:
    action = _action(shot)
    row = _cast_row(shot, cid) or {}
    name = _clean(row.get("character"))
    texts = " ".join(_text_of(action.get(k)) for k in ("primary_action", "listener_reaction", "lead_in_reaction"))
    by = list(action.get("listener_reaction_by") or []) + list(action.get("lead_in_reaction_by") or [])
    return cid in by or cid in texts or bool(name and name in texts)


def _reactors(shot: dict[str, Any]) -> list[str]:
    """Non-speakers whose authored reaction plays inside this speaking shot (they keep their face: a two-shot)."""
    action = _action(shot)
    who = speaker_id(shot)
    by = [c for c in action.get("listener_reaction_by") or [] if c != who and c in visible_cast(shot)]
    if not by and listener_reaction(shot) and listener_id(shot) in visible_cast(shot):
        by = [listener_id(shot)]
    return by


def _grammar_options(shot: dict[str, Any]) -> list[tuple[str, str]]:
    """[(scale, frame kind)] the director may give a compiler-scaled shot, the default first; [] when the frame is
    fixed by its content (an entrance / WIDE, a group of three, an off-screen line)."""
    vis = visible_cast(shot)
    if _scale(shot) not in (CU, MCU, MS) or len(vis) >= 3 or not vis:
        return []
    if not speaking(shot):
        if (_action(shot).get("interaction") or {}).get("own_shot"):
            # an action shot of one character on another frames both whole (焚骨宴 E01 2026-12-04): an MCU that breaks a
            # run would crop the actor, the target or the contact between them
            return []
        kind = _frame_kind(shot)
        return [(MS, kind), (MCU, kind)]          # silent action: MEDIUM keeps the hands, MCU breaks a run
    who = speaker_id(shot)
    if not who or who not in vis:
        return []
    others = [c for c in vis if c != who]
    if _reactors(shot):
        # the listener's authored reaction plays in frame: a front/back two-shot (stacked for 9:16), MEDIUM or MCU
        return [(MS, "TWO"), (MCU, "TWO")] if len(others) == 1 else []
    opts: list[tuple[str, str]] = []
    # a 哭腔 line may drop a listener its text only names (its eyes on her skirt): the crying face plays alone
    sob = texture_single(shot)
    removable = all(_clean((_cast_row(shot, c) or {}).get("face_visibility")).upper() in _REMOVABLE_LISTENER
                    and (sob or not _named_in_text(shot, c)) for c in others)
    if not others or removable:
        opts += [(MCU, "SINGLE"), (CU, "SINGLE")]
    if others or listener_id(shot):
        opts += [(MCU, "OTS"), (MS, "OTS")]
    return opts


def _set_grammar(contract: dict[str, Any], shot: dict[str, Any], scale: str, kind: str, reason: str,
                 applied: list[str]) -> None:
    """Write one decision: the scale (camera_plan, shot_size, camera text) and the listener framing."""
    sid = _clean(shot.get("shot_id"))
    spec = shot.setdefault("prompt_spec", {})
    plan = _camera_plan(shot)
    who = speaker_id(shot)
    before = (_scale(shot), _frame_kind(shot))
    others = [c for c in visible_cast(shot) if c != who]
    role = _role(shot)
    if not who or not speaking(shot):
        # E29 S1 (1101, 2026-11-26): a silent unit has no speaker, so "others" was its whole visible cast and a
        # SINGLE decision emptied it.  The listener framing is a dialogue decision; a silent unit keeps its cast
        # and its framing, the director only changes the scale.
        kind = _frame_kind(shot)
    elif kind == "SINGLE" and others:
        spec["cast"] = [r for r in spec.get("cast") or []
                        if not (isinstance(r, dict) and _clean(r.get("character_id") or r.get("character")) in others)]
        for key in ("entity_presence", "entity_states"):
            if isinstance(role.get(key), dict):
                for cid in others:
                    role[key].pop(cid, None)
        for key in ("start_framing", "end_framing"):
            if isinstance(plan.get(key), str):
                plan[key] = _OTS_CLAUSE.sub("", plan[key])
        shot["camera"] = re.sub(r"，过肩[^，；]*", "", _clean(shot.get("camera")))
    elif kind == "TWO" and others:
        # DIRECTOR_TWO_SHOT_OTS_CLEANUP (US cartoon "Ransom of Red Chief" E01 2026-12-15, VU-009 35.8 s / VU-017
        # 71.5 s: the same person twice in frame): a plain TWO decision (front/back two-shot, contract note
        # SHOT_GRAMMAR:E01-S01-09:CLOSE_UP/OTS->MEDIUM_CLOSE_UP/TWO) kept the writer's over-the-shoulder residue --
        # camera "…，过肩Bill Driscoll", the listener BACK_AND_SHOULDERS_ONLY and start_framing "X的后脑与肩在前景
        # 虚化" -- so the model drew the listener once from behind and once facing.  Every TWO decision clears it
        # the way _set_two_shot does: the listener keeps a face (profile), no over-the-shoulder clause.
        for key in ("start_framing", "end_framing"):
            if isinstance(plan.get(key), str):
                plan[key] = _OTS_CLAUSE.sub("", plan[key])
        shot["camera"] = re.sub(r"，过肩[^，；]*", "", _clean(shot.get("camera")))
        for cid in others:
            row = _cast_row(shot, cid)
            if row is not None and _clean(row.get("face_visibility")).upper() in _REMOVABLE_LISTENER:
                row["face_visibility"] = TWO_SHOT_LISTENER
    elif kind == "OTS":
        lid = others[0] if others else listener_id(shot)
        row = _cast_row(shot, lid) if lid else None
        if row is not None:
            row["face_visibility"] = OTS_LISTENER
        elif lid:
            spec.setdefault("cast", []).append(_added_cast_row(contract, lid, shot, OTS_LISTENER))
            _mark_added_visible(role, lid)
    if plan:
        plan["shot_scale"] = scale
    shot["shot_size"] = scale
    camera = _clean(shot.get("camera"))
    if _SCALE_HEAD.match(camera):
        shot["camera"] = _SCALE_HEAD.sub(scale, camera, count=1)
    framing = {"SINGLE": "SINGLE", "OTS": OTS_LISTENER}.get(kind, kind)
    spec.setdefault("director", {})["shot_grammar"] = {"scale": scale, "framing": framing, "reason": reason,
                                                       "original": {"scale": before[0], "framing": before[1]}}
    if before != (scale, kind):
        applied.append(f"SHOT_GRAMMAR:{sid}:{before[0]}/{before[1]}->{scale}/{kind}")


def _hardest_index(shots: list[dict[str, Any]], idx: list[int]) -> int | None:
    speaking_idx = [i for i in idx if speaking(shots[i])]
    for test, last in ((lambda s: _hardest(s), False),
                       (lambda s: _camera_plan(s).get("motion_direction") == "PUSH_IN", False),
                       (lambda s: beat_role(s) == "TURN", False),
                       (lambda s: beat_role(s) in {"REVEAL", "PAYOFF", "ATTACK"}, True)):
        hit = [i for i in speaking_idx if test(shots[i])]
        if hit:
            return hit[-1] if last else hit[0]
    return None


def _apply_scene_grammar(contract: dict[str, Any], shots: list[dict[str, Any]], idx: list[int], people: set[str],
                         applied: list[str], advisories: list[str], *, landscape: bool = False,
                         reaction_cut: dict[int, tuple[str, str]] | None = None) -> set[int]:
    """Plan one scene; returns the indices whose listener framing the grammar decided (``landscape``: 16:9 branch;
    ``reaction_cut``: replies that open on the reactor's lead-in after an information-change beat -- an MCU on the
    reactor's face, a single on 9:16, over the shoulder on 16:9)."""
    cuts = reaction_cut or {}
    flexible = {i: _grammar_options(shots[i]) for i in idx if _grammar_shot(shots[i])
                and not (_spec(shots[i]).get("director") or {}).get("mirror_of")}
    flexible = {i: o for i, o in flexible.items() if o and not _take.held(shots[i])}
    if not flexible:
        return set()
    hardest = _hardest_index(shots, idx)
    idx = [i for i in idx if not _take.held(shots[i])]  # STEADY_TAKE_V1: sizes are mixed from cut to cut
    sob = {i for i in flexible if texture_single(shots[i])}
    first_line = next((i for i in idx if i in flexible and i not in sob), None)
    plan: dict[int, tuple[str, str, str]] = {}
    for i, opts in flexible.items():
        if i in sob:
            prefs = ((CU, "SINGLE"), (MCU, "SINGLE")) if i == hardest else ((MCU, "SINGLE"), (CU, "SINGLE"))
            pick = next((o for o in prefs if o in opts), None)
            if pick:
                plan[i] = (*pick, "vocal texture 哭腔: the crying line plays on its own face (a single)")
                continue
            advisories.append(f"TEXTURE_SINGLE_UNAVAILABLE:{_clean(shots[i].get('shot_id'))}")
        if i == hardest:
            pick = next((o for o in ((CU, "SINGLE"), (MCU, "OTS"), (MCU, "TWO")) if o in opts), opts[0])
            plan[i] = (*pick, "hardest line of the scene: the tightest shot")
        elif i in cuts:
            prefs = ((MCU, "OTS"), (MCU, "SINGLE"), (MCU, "TWO")) if landscape else \
                ((MCU, "SINGLE"), (MCU, "OTS"), (MCU, "TWO"))
            pick = next((o for o in prefs if o in opts), opts[0])
            plan[i] = (*pick, f"reaction cut after {cuts[i][0]}: the shot opens on the listener's face")
        elif landscape and speaking(shots[i]) and (MCU, "OTS") in opts:
            plan[i] = (MCU, "OTS", "dialogue default on 16:9: over-the-shoulder MCU, shot / reverse shot on one axis")
        elif landscape and opts[0][1] == "TWO" and speaking(shots[i]):
            plan[i] = (MS, "TWO", "the listener reacts in frame: side-by-side two-shot (16:9)")
        elif opts[0] == (MCU, "SINGLE"):
            plan[i] = (MCU, "SINGLE", "dialogue default on 9:16: MCU single (a MEDIUM face is small on a phone)")
        elif opts[0] == (MCU, "OTS"):
            plan[i] = (MCU, "OTS", "dialogue MCU, the named listener kept over the shoulder")
        elif opts[0][1] == "TWO" and speaking(shots[i]):
            plan[i] = (MS, "TWO", "the listener reacts in frame: front/back two-shot")
        else:
            plan[i] = (*opts[0], "silent action: MEDIUM keeps hands and props in frame")
    multi = len(people) >= 2

    def kind_of(i: int) -> tuple[str, str]:
        return (plan[i][0], plan[i][1]) if i in plan else (_scale(shots[i]), _frame_kind(shots[i]))

    def groups() -> int:
        return sum(1 for i in idx if kind_of(i)[1] != "SINGLE")

    need = min(LANDSCAPE_GROUP_FLOOR if landscape else GRAMMAR_GROUP_FLOOR, len(idx)) if multi else 0
    # DP9 floor: the scene's first line gives the geography (OTS MEDIUM), then OTS MCUs spread over the scene
    order = ([first_line] if first_line is not None and first_line != hardest else []) + \
        [i for i in flexible if i not in (first_line, hardest) and i not in sob][::2] + \
        [i for i in flexible if i not in (first_line, hardest) and i not in sob][1::2]
    for i in order:
        if groups() >= need:
            break
        if kind_of(i)[1] == "SINGLE" and (MCU, "OTS") in flexible[i]:
            scale = MS if i == first_line else MCU
            plan[i] = (scale, "OTS", "two-person floor (DP9): listener over the shoulder" +
                       (", the scene's geography" if i == first_line else ""))
    if groups() < need and multi:
        advisories.append(f"SHOT_GRAMMAR_GROUP_FLOOR_UNMET:{_clean(shots[idx[0]].get('scene_id'))}")
    # no more than GRAMMAR_MAX_RUN consecutive units with the same size + framing
    for pos in range(GRAMMAR_MAX_RUN, len(idx)):
        window = [kind_of(idx[pos - k]) for k in range(GRAMMAR_MAX_RUN + 1)]
        if len(set(window)) > 1:
            continue
        for j in (idx[pos], idx[pos - 1]):
            if j not in flexible or j == hardest or j in cuts or j in sob:
                continue
            current = kind_of(j)
            at = idx.index(j)
            neighbours = {kind_of(k) for k in idx[max(0, at - 1):at] + idx[at + 1:at + 2]}
            choices = [o for o in flexible[j] if o != current and o not in neighbours and o[0] != CU]
            if current[1] != "SINGLE" and groups() <= need:
                choices = [o for o in choices if o[1] != "SINGLE"]
            if choices:
                plan[j] = (*choices[0], f"break a run of {GRAMMAR_MAX_RUN + 1} identical {current[0]}/{current[1]} units")
                break
        else:
            advisories.append(f"SHOT_GRAMMAR_RUN_KEPT:{_clean(shots[idx[pos]].get('shot_id'))}")
    for i, (scale, kind, reason) in plan.items():
        _set_grammar(contract, shots[i], scale, kind, reason, applied)
    return set(plan)


def _two_shot_listener(shot: dict[str, Any], people: set[str]) -> str:
    """The listener a speaking shot can turn into a two-shot with ('' when it cannot: a writer-scaled shot, a third
    person in frame, no listener in the scene)."""
    who = speaker_id(shot)
    if not speaking(shot) or not _grammar_shot(shot) or not who or who not in visible_cast(shot):
        return ""
    if _clean((_cast_row(shot, who) or {}).get("face_visibility")).upper() not in _FRONT_FACE:
        return ""
    others = [c for c in visible_cast(shot) if c != who]
    lid = others[0] if len(others) == 1 else (listener_id(shot) if not others else "")
    if not lid or lid == who or lid not in people:
        return ""
    face = _clean((_cast_row(shot, lid) or {}).get("face_visibility")).upper()
    if face and face not in _REMOVABLE_LISTENER | {"BACK_AND_SHOULDERS_ONLY", TWO_SHOT_LISTENER}:
        return ""          # the writer chose this listener's framing (profile, bust, hands ...): keep it
    return lid


def _set_two_shot(contract: dict[str, Any], shot: dict[str, Any], lid: str, reason: str, applied: list[str]) -> None:
    """A speaking two-shot for 9:16: MEDIUM, the speaker three-quarter to camera, the listener nearer the camera in
    profile with the lips closed (lab 2026-12-04 clip b: only the speaker's mouth moved)."""
    spec = shot.setdefault("prompt_spec", {})
    _set_grammar(contract, shot, MS, "TWO", reason, applied)
    row = _cast_row(shot, lid)
    if row is not None:
        row["face_visibility"] = TWO_SHOT_LISTENER
    else:
        spec.setdefault("cast", []).append(_added_cast_row(contract, lid, shot, TWO_SHOT_LISTENER))
        _mark_added_visible(_role(shot), lid)
        if isinstance(shot.get("visible_subject_ids"), list) and lid not in shot["visible_subject_ids"]:
            shot["visible_subject_ids"].append(lid)
    plan = _camera_plan(shot)
    for key in ("start_framing", "end_framing"):
        if isinstance(plan.get(key), str):
            plan[key] = _OTS_CLAUSE.sub("", plan[key])
    shot["camera"] = re.sub(r"，过肩[^，；]*", "", _clean(shot.get("camera")))
    director = spec.setdefault("director", {})
    director["listener_framing"] = TWO_SHOT_LISTENER
    director["coverage_two_shot"] = {"speaker": speaker_id(shot), "listener": lid,
                                     "rule": "owner 2026-12-04: break shot / reverse-shot runs with a two-shot; the "
                                             "listener in profile keeps the lips closed"}
    applied.append(f"COVERAGE_TWO_SHOT:{_clean(shot.get('shot_id'))}:{lid}")


def _apply_coverage_mix(contract: dict[str, Any], shots: list[dict[str, Any]], idx: list[int], people: set[str],
                        applied: list[str], advisories: list[str], *, keep: set[int], en: bool = False,
                        takes_of: dict[int, list[int]] | None = None) -> None:
    """9:16: no more than COVERAGE_ONE_FACE_RUN_MAX one-face shots (single / over-the-shoulder) in a row, and a
    dialogue scene of >= COVERAGE_DIALOGUE_SCENE_LINES lines gets at least one two-face framing.  A run is broken at
    its middle by a speaking two-shot; a line whose listener reacts in frame (the reaction then reads on a face) or
    that touches the other person goes first.  ``keep``: shots whose framing another rule owns (the hardest line's
    tight single, a reaction cut on the reactor's face, the scene's push-in, a mirrored opening)."""
    if len(people) < 2:
        return
    lines = sum(1 for i in idx if speaking(shots[i]))
    idx = [i for i in idx if len((takes_of or {}).get(i) or [i]) == 1]  # STEADY_TAKE_V1: a take is framed as one (_apply_takes)
    if not idx:
        return
    budget = max(1, lines // 3)

    def score(i: int) -> int:
        shot = shots[i]
        lid = _two_shot_listener(shot, people)
        reacts = lid in (_action(shot).get("listener_reaction_by") or []) or bool(listener_reaction(shot))
        contact = _clean(_action(shot).get("interaction_mode")).upper() == "CONTACT"
        return 2 * int(reacts) + int(contact)

    def eligible(i: int) -> bool:
        shot = shots[i]
        return (i not in keep and not is_push_in(_camera_plan(shot)) and not _hardest(shot)
                and not (_spec(shot).get("director") or {}).get("mirror_of") and bool(_two_shot_listener(shot, people)))

    done = 0
    skipped: set[int] = set()
    while done < budget:
        kinds = [render_kind(shots[i]) for i in idx]
        runs = [(s, n) for s, n in _one_face_runs(kinds) if n > COVERAGE_ONE_FACE_RUN_MAX and s not in skipped]
        if not runs:
            break
        s, n = runs[0]
        cands = [p for p in range(s, s + n) if eligible(idx[p])]
        if not cands:
            skipped.add(s)
            advisories.append(f"COVERAGE_RUN_KEPT:{_clean(shots[idx[s]].get('shot_id'))}:{n}")
            continue
        p = min(cands, key=lambda q: (max(q - s, s + n - 1 - q), -score(idx[q]), q))
        i = idx[p]
        _set_two_shot(contract, shots[i], _two_shot_listener(shots[i], people),
                      f"coverage mix: break a run of {n} one-face shots (shot / reverse shot) with a two-shot", applied)
        done += 1
    kinds = [render_kind(shots[i]) for i in idx]
    if lines >= COVERAGE_DIALOGUE_SCENE_LINES and not any(k in ("TWO", "GROUP") for k in kinds):
        cands = [i for i in idx if eligible(i)]
        if cands:
            mid = idx[len(idx) // 2]
            i = min(cands, key=lambda q: (-score(q), abs(q - mid), q))
            _set_two_shot(contract, shots[i], _two_shot_listener(shots[i], people),
                          "coverage mix: a dialogue scene gets at least one two-shot", applied)
        else:
            advisories.append(f"COVERAGE_NO_TWO_SHOT:{_clean(shots[idx[0]].get('scene_id'))}")
    if en:
        # English lines (2026-12-07, ReelShort EP01: listener / reaction shots 35-43 % of the runtime): a line whose
        # listener has an authored reaction is played as a two-shot, so the reaction reads on a face during the line
        # (no added shot); at most one per EN_LISTENER_TWO_SHOT_PER_LINES lines of the scene
        extra = max(1, lines // EN_LISTENER_TWO_SHOT_PER_LINES)
        cands = [i for i in idx if eligible(i) and score(i) >= 2 and render_kind(shots[i]) in ONE_FACE_KINDS]
        for i in cands[:extra]:
            _set_two_shot(contract, shots[i], _two_shot_listener(shots[i], people),
                          "English listener shot: the listener's authored reaction plays on a face during the line",
                          applied)


def _apply_cu_mcu_ceiling(contract: dict[str, Any], shots: list[dict[str, Any]], decided: set[int],
                          applied: list[str], advisories: list[str], *,
                          ceiling: float = GRAMMAR_CU_MCU_CEILING) -> None:
    """Keep DP9's CU+MCU <= 80 % (16:9: 65 %): widen director-decided OTS MCUs (then singles, as OTS) to MEDIUM."""
    total = len(shots)
    if not total:
        return

    def ratio() -> float:
        return sum(1 for s in shots if _scale(s) in _CU_MCU) / total

    rank = {"OTS": 0, "TWO": 1, "SINGLE": 2}
    pool = sorted((i for i in decided if _scale(shots[i]) == MCU and not texture_single(shots[i])),
                  key=lambda i: (rank.get(_frame_kind(shots[i]), 3), i))
    for i in pool:
        if ratio() <= ceiling + 1e-9:
            return
        opts = _grammar_options(shots[i])
        kind = _frame_kind(shots[i])
        pick = (MS, kind) if (MS, kind) in opts else ((MS, "OTS") if (MS, "OTS") in opts else None)
        if pick:
            _set_grammar(contract, shots[i], pick[0], pick[1],
                         "DP9 ceiling: CU+MCU <= 80 %" if ceiling == GRAMMAR_CU_MCU_CEILING
                         else f"16:9 ceiling: CU+MCU <= {round(ceiling * 100)} %", applied)
    if ratio() > ceiling + 1e-9:
        advisories.append(f"SHOT_GRAMMAR_CU_MCU_OVER:{ratio():.2f}")


# --------------------------------------------------------------------------- STEADY_TAKE_V1 (ROAN "Everyday finds" E02)
def _apply_takes(contract: dict[str, Any], shots: list[dict[str, Any]], applied: list[str]) -> None:
    """The rows of one take are one picture: the size and camera of its first row (never tighter than a frame that holds
    everybody), and the same people in it from the row in which each of them is there.  A listener who speaks later in
    the take shows the mouth, not a profile or a back.  The one slow push-in stays on its row."""
    for take in _take.takes(shots):
        if len(take) < 2:
            continue
        first = shots[take[0]]
        people: list[str] = []
        arrives: dict[str, int] = {}
        for i in take:
            entering = set(_continuity(shots[i]).get("entrance") or [])
            for cid in visible_cast(shots[i]):
                if cid not in people:
                    people.append(cid)
                    arrives[cid] = i if cid in entering else take[0]
        people = people[:MASTER_MAX_PEOPLE]
        talkers = {speaker_id(shots[i]) for i in take if speaking(shots[i])}
        scale = _scale(first)
        if len(people) >= 2 and scale in _CU_MCU and not (len(people) == 2 and scale == MCU):
            scale = MS
        if len(people) >= 3 and scale in (MS, MCU, CU):
            scale = MASTER_SCALE
        for i in take:
            shot = shots[i]
            spec = shot.setdefault("prompt_spec", {})
            plan = spec.setdefault("camera_plan", {})
            before = (_scale(shot), tuple(sorted(visible_cast(shot))))
            for cid in people:
                if arrives[cid] > i:
                    continue
                face = MASTER_LISTENER_FACE if cid in talkers and cid != speaker_id(shot) else ""
                row = _cast_row(shot, cid)
                if row is None:
                    spec.setdefault("cast", []).append(_added_cast_row(contract, cid, shot, face or MASTER_LISTENER_FACE))
                    _mark_added_visible(_role(shot), cid)
                    if isinstance(shot.get("visible_subject_ids"), list) and cid not in shot["visible_subject_ids"]:
                        shot["visible_subject_ids"].append(cid)
                elif face or _PARTIAL_FACE.search(_clean(row.get("face_visibility")).upper()) or \
                        _clean(row.get("face_visibility")).upper() == TWO_SHOT_LISTENER:
                    row["face_visibility"] = face or MASTER_LISTENER_FACE
            for key in ("shot_scale", "camera_height", "camera_side"):
                value = scale if key == "shot_scale" else _camera_plan(first).get(key)
                if value:
                    plan[key] = value
            for key in ("start_framing", "end_framing"):
                if isinstance(plan.get(key), str):
                    plan[key] = _OTS_CLAUSE.sub("", plan[key])
            shot["shot_size"] = scale
            camera = re.sub(r"，过肩[^，；]*", "", _clean(shot.get("camera")))
            shot["camera"] = _SCALE_HEAD.sub(scale, camera, count=1) if _SCALE_HEAD.match(camera) else camera
            spec.setdefault("director", {})["take"] = {"first": _clean(first.get("shot_id")), "row": take.index(i) + 1,
                                                       "rows": len(take)}
            if before != (scale, tuple(sorted(visible_cast(shot)))):
                applied.append(f"TAKE:{_clean(shot.get('shot_id'))}<-{_clean(first.get('shot_id'))}:{scale}:{len(people)}")


_HAND_ZH = {"left": "左手", "right": "右手", "both": "双手"}
_HAND_EN = {"left": "left hand holds", "right": "right hand holds", "both": "both hands hold"}


def _apply_positions(contract: dict[str, Any], shots: list[dict[str, Any]], applied: list[str]) -> None:
    """Everybody this pass put into a frame is in its START state too: where he stands and what he holds, from the
    scene's own ledger.  The state was written for the row's own people, so the start frame of a take drew the sister
    without a word about where she stands ("Everyday finds" E03 clips 2, 3, 6 and 8)."""
    english = {_clean(r.get("character_id")): _clean(r.get("english_name") or r.get("canonical_name"))
               for r in contract.get("character_entities") or [] if isinstance(r, dict)}
    for shot in shots:
        block = _continuity(shot)
        state = block.get("state") if isinstance(block.get("state"), dict) else {}
        start = state.get("start") if isinstance(state.get("start"), dict) else {}
        known = start.get("people")
        if not isinstance(known, dict) or not known or not isinstance(state.get("start_zh"), list):
            continue
        for cid in visible_cast(shot):
            here = (block.get("present") or {}).get(cid)
            if cid in known or not isinstance(here, dict) or not _clean(here.get("where")):
                continue
            row = _cast_row(shot, cid) or {}
            if row.get("first_frame_visible", True) is False:
                continue
            name = _name_of(contract, cid, shot)
            at, where_en = len(known), _clean(here.get("where_en"))
            gap = " " if re.match(r"[A-Za-z]", _clean(here["where"])) and re.search(r"[A-Za-z]$", name) else ""
            lines_zh = [f"{name}{gap}{_clean(here['where'])}，不看镜头"]
            lines_en = [f"{english.get(cid) or name} is {where_en.rstrip('.')}, eyes away from the camera"] \
                if where_en and where_en.isascii() else []
            known[cid] = {"where": here["where"], "posture": here.get("posture", "")}
            block.setdefault("people", {}).setdefault(cid, dict(here))
            state["start_zh"][at:at] = lines_zh
            if lines_en and isinstance(state.get("start_en"), list):
                state["start_en"][at:at] = lines_en
            for prop in block.get("props") or []:
                held = prop.get("start") if isinstance(prop.get("start"), dict) else {}
                if held.get("holder") != cid:
                    continue
                # without its look "letter" was drawn as a second envelope in the added person's hand (E03 clips 6, 8)
                look = f"（{_clean(prop.get('look_zh'))}）" if _clean(prop.get("look_zh")) else ""
                zh = f"{_clean(prop.get('name'))}{look}在{name}{_HAND_ZH.get(_clean(held.get('hand')), '手')}里"
                if zh not in state["start_zh"]:
                    state["start_zh"].append(zh)
                if lines_en and isinstance(state.get("start_en"), list) and _clean(prop.get("name_en")).isascii():
                    state["start_en"].append(f"{english.get(cid) or name}'s {_HAND_EN.get(_clean(held.get('hand')), 'hand holds')} "
                                             f"the {_clean(prop.get('name_en'))}")
            applied.append(f"POSITION:{_clean(shot.get('shot_id'))}:{cid}")


def _apply_cut_sizes(shots: list[dict[str, Any]], applied: list[str]) -> None:
    """Where the writer put people on sides the camera no longer turns with the speaker, so a cut between two pictures of
    the same people at the same size is a jump: the second one is framed closer when it only talks or lands the scene,
    wider when people do something in it."""
    before: tuple[Any, ...] | None = None
    for take in _take.takes(shots):
        first = shots[take[0]]
        people = sorted({c for i in take for c in visible_cast(shots[i])})
        sided = bool(_take.placed(first, people)) and beat_role(first) != "INSERT"
        now = (_clean(first.get("scene_id")), people, _scale(first))
        scale = ""
        if sided and len(people) >= 3 and now[2] in (CU, MCU, MS):
            scale = MASTER_SCALE  # three people side by side do not fit a 9:16 waist-up frame
        elif sided and before == now and now[2] in (MS, MCU) and not any(_hardest(shots[i]) for i in take):
            talk = all(speaking(shots[i]) for i in take) or any(beat_role(shots[i]) in ("ENDING", "REVEAL") for i in take)
            scale = MS if now[2] == MCU else MCU if talk else MASTER_SCALE
        if scale:
            for i in take:
                shot = shots[i]
                _camera_plan(shot)["shot_scale"] = shot["shot_size"] = scale
                camera = _clean(shot.get("camera"))
                if _SCALE_HEAD.match(camera):
                    shot["camera"] = _SCALE_HEAD.sub(scale, camera, count=1)
                applied.append(f"CUT_SIZE:{_clean(shot.get('shot_id'))}:{now[2]}->{scale}")
            now = (now[0], now[1], scale)
        before = now if sided else None


# --------------------------------------------------------------------------- CONTINUITY_V1 (0899 E20 2026-11-30)
#: the master: the first shot of a multi-person scene with an authored ``@站位`` shows the scene's geography (who sits
#: where, the door, the props on the table) in one medium-wide frame with every present face, bound to the location
#: plate; the scale is outside the vertical grammar's options, so the grammar pass leaves it alone.
MASTER_SCALE = "MEDIUM_WIDE"
MASTER_LISTENER_FACE = "THREE_QUARTER_BUST"
MASTER_MAX_PEOPLE = 3


def _continuity(shot: dict[str, Any]) -> dict[str, Any]:
    block = _spec(shot).get("continuity")
    return block if isinstance(block, dict) else {}


def _apply_continuity(contract: dict[str, Any], shots: list[dict[str, Any]], idx: list[int], applied: list[str],
                      advisories: list[str]) -> None:
    """The master framing of the scene's first shot + the key-moment coverage check (advisory only)."""
    if not idx:
        return
    first = shots[idx[0]]
    block = _continuity(first)
    people = [c for c in block.get("master_people") or [] if c][:MASTER_MAX_PEOPLE]
    if block.get("master") and len(people) >= 2:
        spec = first.setdefault("prompt_spec", {})
        sid = _clean(first.get("shot_id"))
        rows = {(_clean(r.get("character_id"))): r for r in spec.get("cast") or [] if isinstance(r, dict)}
        role = _role(first)
        for cid in people:
            row = rows.get(cid)
            if row is None:
                spec.setdefault("cast", []).append(_added_cast_row(contract, cid, first, MASTER_LISTENER_FACE))
                _mark_added_visible(role, cid)
            elif cid != speaker_id(first) and _PARTIAL_FACE.search(_clean(row.get("face_visibility")).upper()):
                row["face_visibility"] = MASTER_LISTENER_FACE
        plan = spec.setdefault("camera_plan", {})
        before = _scale(first)
        plan.update(shot_scale=MASTER_SCALE, scale_source="continuity_master")
        for key in ("start_framing", "end_framing"):
            if isinstance(plan.get(key), str):
                plan[key] = _OTS_CLAUSE.sub("", plan[key])
        first["shot_size"] = MASTER_SCALE
        camera = _clean(first.get("camera"))
        first["camera"] = _SCALE_HEAD.sub(MASTER_SCALE, camera, count=1) if _SCALE_HEAD.match(camera) else camera
        spec.setdefault("space", {})["establishing"] = True
        spec.setdefault("director", {})["master"] = {"people": people, "scale": MASTER_SCALE,
                                                     "reason": "the scene's geography first (CONTINUITY_V1)",
                                                     "original_scale": before}
        applied.append(f"MASTER:{sid}:{before}->{MASTER_SCALE}")
    looks = [i for i in idx if _continuity(shots[i]).get("key_moment", {}).get("role") == "LOOK"]
    for i in looks:
        roles = [_continuity(shots[j]).get("key_moment", {}).get("role") for j in idx if j > i][:3]
        if "POV_INSERT" not in roles[:1] or "REACTION" not in roles[:2]:
            advisories.append(f"KEY_MOMENT_UNCOVERED:{_clean(shots[i].get('shot_id'))}")


def _setup(shot: dict[str, Any]) -> tuple[Any, ...]:
    cast = tuple(sorted((_clean(r.get("character_id")), _clean(r.get("face_visibility")).upper())
                        for r in _spec(shot).get("cast") or [] if isinstance(r, dict)))
    plan = _camera_plan(shot)
    return (_scale(shot), _clean(plan.get("camera_side")), cast)


def _apply_start_frame_source(shots: list[dict[str, Any]], applied: list[str]) -> None:
    """STATE_LEDGER (owner review of the E20 demo, 2026-11-30): where each CONTINUITY_V1 shot's first frame comes from.
    ``PREVIOUS_TAIL`` -- a cut-on-action continuation in the SAME camera setup (same scale, side and people / face
    visibility) whose entry carries the previous shot's exit: the previous clip's real tail (texture-normalised by
    tail_frame_normalize, #344) so the action literally continues; ``LEDGER_KEYFRAME`` -- every other shot: its own
    keyframe drawn from the ledger's START state (props, doors, positions, gaze) and checked by the storyboard review.
    A different setup never opens on the previous tail (the tail would carry the old framing / a state the next
    shot's plan does not have)."""
    prev = None
    for shot in shots:
        block = _continuity(shot)
        if not block:
            prev = None
            continue
        # a cutaway to a point-of-view insert and back (look -> what is seen -> the same setup again) continues from
        # the last shot before the insert
        same_scene = prev is not None and _clean(prev.get("scene_id")) == _clean(shot.get("scene_id"))
        tail = bool(same_scene and _continuity(prev).get("exit") and block.get("entry")
                    and _setup(prev) == _setup(shot) and beat_role(shot) != "INSERT")
        block["start_frame_source"] = "PREVIOUS_TAIL" if tail else "LEDGER_KEYFRAME"
        if tail:
            block["start_frame_tail_of"] = _clean(prev.get("shot_id"))
            applied.append(f"START_FROM_PREVIOUS_TAIL:{_clean(shot.get('shot_id'))}<-{_clean(prev.get('shot_id'))}")
        if beat_role(shot) != "INSERT":
            prev = shot


# --------------------------------------------------------------------------- silent units policy (E27 2026-11-25)
#: 1101 E27 S01: 4 of 9 units were silent 2.5-3 s procedure inserts nobody could read.  The screenplay compiler
#: folds / merges them (screenplay_compile.apply_silent_policy); this pass only reports what is left on any contract
#: (also a non-screenplay one): two silent units in a row (the music passage excepted), more than one silent unit
#: per scene (music passage / reaction close-ups exempt), a silent-heavy opening.  Advisories only, never a gate.
SILENT_EXEMPT_ROLES = frozenset({"MUSIC_PASSAGE", "REACTION"})
SILENT_PER_SCENE_MAX = 1
OPENING_WINDOW_SECONDS = 10.0


def silent_policy_advisories(shots: list[dict[str, Any]], exempt: Any = ()) -> list[str]:
    """``exempt``: shot ids that never count (the evidence close-ups next to an information-change beat)."""
    out: list[str] = []
    free = {i for i, s in enumerate(shots) if _clean(s.get("shot_id")) in exempt} if exempt else set()
    for scene_id, idx in _scenes(shots):
        silent = [i for i in idx if not speaking(shots[i])]
        counted = [i for i in silent if beat_role(shots[i]) not in SILENT_EXEMPT_ROLES and i not in free]
        if len(counted) > SILENT_PER_SCENE_MAX:
            out.append(f"SILENT_UNITS_OVER:{scene_id}:{len(counted)}")
        for a, b in zip(idx, idx[1:]):
            if a in silent and b in silent and not (beat_role(shots[a]) == beat_role(shots[b]) == "MUSIC_PASSAGE") \
                    and a not in free and b not in free:
                out.append(f"SILENT_RUN:{_clean(shots[b].get('shot_id'))}")
    clock, heavy = 0.0, 0
    for shot in shots:
        if clock >= OPENING_WINDOW_SECONDS:
            break
        heavy += 0 if speaking(shot) else 1
        try:
            clock += float(shot.get("target_seconds") or 0)
        except (TypeError, ValueError):
            pass
    if heavy >= 2:
        out.append(f"OPENING_SILENT_HEAVY:{heavy}")
    return out


def _apply_short_units(shots: list[dict[str, Any]], applied: list[str]) -> None:
    """2 s H3 floor: a dedicated silent reaction / insert plays 1.5-2.5 s (ep3 rhythm) and is requested at 2 s."""
    for shot in shots:
        if beat_role(shot) not in SHORT_ROLES or speaking(shot):
            continue
        old = _num(shot.get("target_seconds"))
        new = old if SHORT_UNIT_RANGE[0] <= old <= SHORT_UNIT_RANGE[1] else SHORT_UNIT_SECONDS
        shot.setdefault("prompt_spec", {}).setdefault("director", {})["short_unit"] = {
            "seconds": new, "rule": "H3 floor <= 2 s: dedicated reaction / insert units run 1.5-2.5 s"}
        if new != old:
            shot["target_seconds"] = new
            applied.append(f"SHORT_UNIT:{_clean(shot.get('shot_id'))}:{old:g}->{new:g}")


def _apply_result_shots(shots: list[dict[str, Any]], applied: list[str]) -> set[int]:
    """Scene card ``result_shot`` (2026-12-07): the screenplay compiler puts the image that lands the scene's outcome
    on the scene's last shot (``prompt_spec.scene_result``); the director keeps that shot's framing (the coverage mix
    never turns it into a two-shot) and ends the shot on that image.  Returns the shot indices."""
    out: set[int] = set()
    for i, shot in enumerate(shots):
        result = _spec(shot).get("scene_result")
        if not isinstance(result, dict) or not (_clean(result.get("en")) or _clean(result.get("zh"))):
            continue
        out.add(i)
        director = shot.setdefault("prompt_spec", {}).setdefault("director", {})
        mark = {"image": _clean(result.get("en")) or _clean(result.get("zh")),
                "rule": "scene card result_shot: the scene ends on the image that lands its outcome"}
        if director.get("result_shot") != mark:
            director["result_shot"] = mark
            applied.append(f"RESULT_SHOT:{_clean(shot.get('shot_id'))}")
    return out


def contract_aspect(contract: dict[str, Any], aspect: Any = None) -> str:
    """'9:16' or '16:9': an explicit ``aspect``, else the episode's (tools/frame_aspect: its lock, else the aspect the
    series / qingshan.json will lock it at), else portrait.  Never raises."""
    try:
        try:
            from tools import frame_aspect as _fa  # noqa: PLC0415
        except ImportError:
            import frame_aspect as _fa  # type: ignore  # noqa: PLC0415
        if aspect is not None:
            return _fa.normalise(aspect)
        return _fa.episode_aspect_ratio(contract.get("episode")) if contract.get("episode") else _fa.PORTRAIT
    except Exception:  # noqa: BLE001
        return "9:16"


def is_directed(contract: Any) -> bool:
    """Does the contract carry the marks of this pass?  (It is not idempotent on its own output.)"""
    return isinstance(contract, dict) and (bool(contract.get("director_pass")) or any(
        isinstance((s.get("prompt_spec") or {}).get("director"), dict)
        for s in contract.get("shots") or [] if isinstance(s, dict)))


def direct(contract: dict[str, Any], *, force: bool = False, aspect: Any = None
           ) -> tuple[dict[str, Any], dict[str, Any]]:
    """(directed contract, report).  LEGACY (and ``force`` False) -> the input object itself, untouched.
    ``aspect`` ('9:16' / '16:9'; default the episode's) picks the shot grammar branch."""
    if not isinstance(contract, dict):
        return contract, {"schema": SCHEMA, "status": "NO_CONTRACT"}
    if not force and not _cp.is_bili_v1(contract):
        return contract, {"schema": SCHEMA, "status": "NOT_APPLICABLE", "profile": _cp.profile_of(contract)}
    before = content_fingerprint(contract)
    landscape = contract_aspect(contract, aspect) == "16:9"
    out = copy.deepcopy(contract)
    shots = [s for s in out.get("shots") or [] if isinstance(s, dict)]
    applied: list[str] = []
    advisories: list[str] = []
    hints = ledger_hints(out)
    hinted_move: set[str] = set()
    if hints is not None:
        by_shot = {_clean(s.get("shot_id")): s for s in shots}
        for row in hints.get("object_first") or []:
            target = by_shot.get(_clean(row.get("shot_id")))
            if target is None:
                continue
            target.setdefault("prompt_spec", {}).setdefault("director", {})["object_first"] = {
                k: row.get(k) for k in ("subject", "of", "then", "counts_as_scene_move")}
            if row.get("counts_as_scene_move"):
                hinted_move.add(_clean(target.get("scene_id")) or "SCENE")
    mirrors = (hints or {}).get("mirror_setups") or {}
    grammar_decided: set[int] = set()
    en = english(out)
    cuts = {j: v for j, v in reaction_cut_targets(shots, any_line=en).items() if not _take.held(shots[j])}
    results = _apply_result_shots(shots, applied)
    for j, (after, reactor) in cuts.items():
        director = shots[j].setdefault("prompt_spec", {}).setdefault("director", {})
        mark = {"after": after, "reactor": reactor,
                "rule": "research report 2026-12-03: the speaker finishes the line, the cut opens on the listener's "
                        "authored reaction"}
        if director.get("reaction_cut") != mark:
            director["reaction_cut"] = mark
            applied.append(f"REACTION_CUT:{_clean(shots[j].get('shot_id'))}<-{after}")
    for scene_id, idx in _scenes(shots):
        people: set[str] = set()  # who is physically in this scene: seen in frame in at least one of its shots
        for i in idx:
            people |= set(visible_cast(shots[i]))
        # one move per scene: an object-first entrance or a writer-authored move already is it
        if isinstance(mirrors.get(scene_id), dict):
            _apply_mirror(shots[idx[0]], mirrors[scene_id], applied)
        object_move = (scene_id in hinted_move) if hints is not None else any(_object_first(shots[i]) for i in idx)
        moved = object_move or any(not _locked(_camera_plan(shots[i])) and _camera_plan(shots[i]) for i in idx)
        marked = [i for i in idx if _hardest(shots[i]) and speaking(shots[i])]
        if len(marked) > 1:
            advisories.append(f"PUSH_IN_EXTRA_MARK:{scene_id}:{len(marked)}")
        target = marked[:1] or [i for i in idx if beat_role(shots[i]) == "TURN" and speaking(shots[i])][:1]
        push_target = target
        if not push_target:
            # 焚骨宴 E02 (2026-12-05): no hardest-line mark and no TURN line in any of the four scenes -> no push at
            # all, a fully locked-off episode ("对白时静止长镜头不切").  The scene's one push then goes to the same
            # line the coverage mix keeps as the hardest (REVEAL / PAYOFF / ATTACK), else the scene's longest line.
            hardest = _hardest_index(shots, idx)
            longest = sorted((i for i in idx if speaking(shots[i])), key=lambda i: -len(dialogue_text(shots[i])))
            push_target = [hardest] if hardest is not None else longest[:1]
        already = any(is_push_in(_camera_plan(shots[i])) for i in idx)
        if not already:
            # a push-in the writer / screenplay compiler already authored on a line is the scene's one push: mark it
            # so S7 lock-off / push-in compensation never stabilise it away
            authored_push = [i for i in idx if speaking(shots[i]) and _camera_plan(shots[i]).get("motion_family")
                             == "DOLLY" and _camera_plan(shots[i]).get("motion_direction") == "PUSH_IN"]
            if authored_push:
                _camera_plan(shots[authored_push[0]])[PUSH_MARK] = True
                applied.append(f"PUSH_IN_ADOPTED:{_clean(shots[authored_push[0]].get('shot_id'))}")
                already = True
        _apply_continuity(out, shots, idx, applied, advisories)
        decided_here = _apply_scene_grammar(out, shots, idx, people, applied, advisories, landscape=landscape,
                                            reaction_cut={j: v for j, v in cuts.items() if j in idx})
        grammar_decided |= decided_here
        for i in idx:
            shot = shots[i]
            spec = shot.setdefault("prompt_spec", {})
            decided: dict[str, Any] = {}
            framing = (spec["director"]["shot_grammar"]["framing"] if i in decided_here
                       else _apply_listener(out, shot, people, applied))
            if framing:
                decided["listener_framing"] = framing
            if speaking(shot):
                klass = action_class(shot)
                decided["speaking_action"] = klass
                if klass == "LARGE":
                    advisories.append(f"LARGE_ACTION_WHILE_SPEAKING:{_clean(shot.get('shot_id'))}")
                if lead_in_reaction(shot):
                    prior = spec.get("director") if isinstance(spec.get("director"), dict) else {}
                    if not prior.get("lead_in_seconds_added"):
                        old = _num(shot.get("target_seconds"))
                        cap = TWO_PERSON_UNIT_MAX_SECONDS if len(visible_cast(shot)) >= 2 else UNIT_HARD_MAX_SECONDS
                        new = round(min(cap, max(float(unit_min_seconds()), old + LEAD_IN_SECONDS)), 3)
                        if new > old:
                            shot["target_seconds"] = new
                            decided["lead_in_seconds_added"] = round(new - old, 3)
                            applied.append(f"LEAD_IN_SECONDS:{_clean(shot.get('shot_id'))}:+{new - old:g}")
                    else:
                        decided["lead_in_seconds_added"] = prior["lead_in_seconds_added"]
            if decided:
                spec["director"] = {**(spec.get("director") if isinstance(spec.get("director"), dict) else {}),
                                    **decided}
        if not landscape:  # 16:9 already leans on two-person coverage (LANDSCAPE_GROUP_FLOOR)
            keep = {j for j in cuts if j in idx} | set(target[:1]) | {i for i in idx if texture_single(shots[i])} \
                | {i for i in idx if i in results}
            hardest = _hardest_index(shots, idx)
            if hardest is not None:
                keep.add(hardest)
            _apply_coverage_mix(out, shots, idx, people, applied, advisories, keep=keep, en=en,
                                takes_of={i: t for t in _take.takes(shots) for i in t})
        if push_target and not moved and not already:
            # PUSH_IN_ADJACENT_V1 (The Ransom of Red Chief E01, 2026-12-15): the scene's one push never lands next to
            # a push-in across the scene boundary (the previous scene's last shot / the next scene's first shot):
            # grouped_camera_contract rejects two adjacent DOLLY:PUSH_IN units, which stopped S2 for good.  Take the
            # first candidate (writer mark, TURN line, hardest, longest) without such a neighbour; none -> the scene
            # stays locked off (advisory), never a block.
            options = _push_candidates(shots, idx, push_target)
            free = [i for i in options if not _push_neighbour(shots, i)]
            if free:
                if free[0] != push_target[0]:
                    advisories.append(f"PUSH_IN_MOVED_ADJACENT:{scene_id}:{_clean(shots[push_target[0]].get('shot_id'))}"
                                      f"->{_clean(shots[free[0]].get('shot_id'))}")
                _apply_push(shots[free[0]], applied)
            else:
                advisories.append(f"PUSH_IN_SKIPPED_ADJACENT:{scene_id}")
        elif len(idx) >= 3 and not marked and not moved and not already:
            advisories.append(f"PUSH_IN_UNMARKED:{scene_id}")
    evidence = _apply_evidence_inserts(shots, applied)
    if grammar_decided:
        if landscape:
            _apply_cu_mcu_ceiling(out, shots, grammar_decided, applied, advisories, ceiling=LANDSCAPE_CU_MCU_CEILING)
        else:
            _apply_cu_mcu_ceiling(out, shots, grammar_decided, applied, advisories)
    _apply_takes(out, shots, applied)
    _apply_cut_sizes(shots, applied)
    _apply_positions(out, shots, applied)
    _apply_start_frame_source(shots, applied)
    _apply_cuts(shots, applied, advisories)
    advisories += silent_policy_advisories(shots, evidence)
    if unit_min_seconds() <= 2:
        _apply_short_units(shots, applied)
    reactions = reaction_coverage(out)
    music = music_passages(out)
    advisories += [f"DEDICATED_REACTION_MISPLACED:{sid}" for sid in reactions["misplaced_dedicated"]]
    advisories += music["codes"]
    # research report 2026-12-03: recorded numbers, advisories only
    info = info_beat_reactions(out, evidence)
    silence = no_dialogue_share(out)
    advisories += [f"INFO_BEAT_NO_REACTION:{sid}" for sid in info["without_reaction"]]
    low, high = reaction_share_range(out)
    if shots and info["share"] < low:
        advisories.append(f"REACTION_SHARE_LOW:{info['share']:.2f}<{low:.2f}")
    elif info["share"] > high:
        advisories.append(f"REACTION_SHARE_HIGH:{info['share']:.2f}>{high:.2f}")
    if silence.get("share") is not None:
        if silence["share"] < NO_DIALOGUE_SHARE_RANGE[0]:
            advisories.append(f"NO_DIALOGUE_SHARE_LOW:{silence['share']:.2f}<{NO_DIALOGUE_SHARE_RANGE[0]:.2f}")
        elif silence["share"] > NO_DIALOGUE_SHARE_RANGE[1]:
            advisories.append(f"NO_DIALOGUE_SHARE_HIGH:{silence['share']:.2f}>{NO_DIALOGUE_SHARE_RANGE[1]:.2f}")
    if hints is not None:
        inserts = [_clean(s.get("shot_id")) for s in shots if beat_role(s) == "INSERT"
                   and _clean(s.get("shot_id")) not in evidence]
        cap = int(hints["insert_max"]) if isinstance(hints.get("insert_max"), int) else 3
        if len(inserts) > cap:
            advisories.append(f"INSERT_ALTERNATIVE:{len(inserts)}>{cap}:"
                              f"{hints.get('insert_alternative_en')}")
    metrics = coverage_metrics(out)
    if metrics["dialogue_seconds"] and metrics["listener_in_frame_share"] < LISTENER_IN_FRAME_TARGET:
        advisories.append(f"LISTENER_IN_FRAME_LOW:{metrics['listener_in_frame_share']:.2f}<{LISTENER_IN_FRAME_TARGET:.2f}")
    metrics["coverage_variety"] = coverage_variety(out)
    metrics["research_craft"] = {"info_beats": info, "no_dialogue": silence,
                                 "evidence_inserts": sorted(evidence),
                                 "reaction_cuts": sorted(_clean(shots[j].get("shot_id")) for j in cuts),
                                 "result_shots": sorted(_clean(shots[i].get("shot_id")) for i in results)}
    after = content_fingerprint(out)
    integrity = [] if before == after else ["DIRECTOR_CHANGED_CONTENT"]
    report = {"schema": SCHEMA, "version": VERSION, "profile": PROFILE,
              "status": "FAIL" if integrity else "PASS", "integrity_failures": integrity,
              "content_sha256": after, "content_sha256_before": before,
              "applied": applied, "advisories": advisories,
              "reactions": reactions, "music_passages": music["runs"], "metrics": metrics}
    if integrity:
        return contract, report
    if _cp.from_contract(out) is None:
        out["craft_profile"] = PROFILE  # contract-only readers (gates, S7 metrics) then see the series' profile
    out["director_pass"] = {k: report[k] for k in ("schema", "version", "profile", "content_sha256", "applied",
                                                   "advisories", "metrics")}
    return out, report


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("contract", type=Path)
    ap.add_argument("--write", action="store_true", help="write the directed contract back (keeps .pre_director)")
    ap.add_argument("--force", action="store_true", help="direct even when the contract is not BILI_V1 (lab)")
    ap.add_argument("--report", type=Path)
    args = ap.parse_args(argv)
    contract = json.loads(args.contract.read_text(encoding="utf-8"))
    directed, report = direct(contract, force=args.force)
    if args.report:
        args.report.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    if args.write and directed is not contract and report.get("status") == "PASS":
        backup = args.contract.with_name(args.contract.stem + ".pre_director.json")
        if not backup.exists():
            backup.write_bytes(args.contract.read_bytes())
        args.contract.write_text(json.dumps(directed, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps({k: report.get(k) for k in ("status", "applied", "advisories", "metrics")}, ensure_ascii=False))
    return 1 if report.get("status") == "FAIL" else 0


if __name__ == "__main__":
    sys.exit(main())
