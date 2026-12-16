#!/usr/bin/env python3
"""MiniMax-H3 renderer over the shared execution plan.

All machine-facing prose is English. Original-language dialogue is the only
text allowed inside ``<d>[Chinese]...</d>`` tags (``<d>[English]...</d>`` when the
unit's ``dialogue_language`` is ``en``).
"""

from __future__ import annotations

import json
import re
from typing import Any

try:
    from tools import bili_carry as _bili  # BILI_V1 L5 carry-through (CHANGE_SPEC WP4); LEGACY never reaches it
except ModuleNotFoundError:  # pragma: no cover
    import bili_carry as _bili
try:
    from tools import h3_scene_chunk as _scene_chunk  # SCENE_CHUNK unit model (owner 2026-11-30)
except ModuleNotFoundError:  # pragma: no cover
    import h3_scene_chunk as _scene_chunk  # type: ignore
try:
    from tools import h3_prompt_fit as _prompt_fit  # final rune-limit fit (焚骨宴 E08 VU-005, 2026-12-10)
except ModuleNotFoundError:  # pragma: no cover
    import h3_prompt_fit as _prompt_fit  # type: ignore
try:
    from tools import performance_variety as _pv
except ModuleNotFoundError:  # pragma: no cover
    import performance_variety as _pv  # type: ignore
try:
    from tools.combat_unit_compiler import combat_shot_lines as _combat_shot_lines
except ModuleNotFoundError:  # pragma: no cover - flat sys.path deployments
    from combat_unit_compiler import combat_shot_lines as _combat_shot_lines

try:
    from tools.provider_scope_projection import (
        instance_cardinality_clauses,
        is_director_prompt_v2,
        is_single_subject_mode,
        is_tight_pov_mode,
        population_clause,
        positive_single_subject_composition_clause,
    )
except ModuleNotFoundError:  # pragma: no cover - flat sys.path deployments
    from provider_scope_projection import (
        instance_cardinality_clauses,
        is_director_prompt_v2,
        is_single_subject_mode,
        is_tight_pov_mode,
        population_clause,
        positive_single_subject_composition_clause,
    )

try:
    from tools.h3_provider_english_contract import (
        H3_CONSTRAINT_ZH,
        CAMERA_LOCK_FROZEN_CLAUSE,
        REDO_FINDING_SENTENCES,
        redo_finding_sentences,
        strict_camera_lock_applies,
        h3_constraint_language,
        require_h3_provider_english_contract,
        validate_h3_provider_text_boundary,
    )
    from tools.prompt_budget_observability import measure_prompt
    from tools.provider_contract_boundary import validate_provider_prompt_boundary
    from tools.provider_semantic_coverage import build_semantic_coverage_receipt
    from tools.wardrobe_identity_contract import h3_adult_female_visual_block
    from tools.visual_culture_contract import prompt_block_en as visual_culture_prompt_block
except ModuleNotFoundError:
    from h3_provider_english_contract import (
        H3_CONSTRAINT_ZH,
        CAMERA_LOCK_FROZEN_CLAUSE,
        REDO_FINDING_SENTENCES,
        redo_finding_sentences,
        strict_camera_lock_applies,
        h3_constraint_language,
        require_h3_provider_english_contract,
        validate_h3_provider_text_boundary,
    )
    from prompt_budget_observability import measure_prompt
    from provider_contract_boundary import validate_provider_prompt_boundary
    from provider_semantic_coverage import build_semantic_coverage_receipt
    from wardrobe_identity_contract import h3_adult_female_visual_block
    from visual_culture_contract import prompt_block_en as visual_culture_prompt_block
try:
    from tools.provider_contract_boundary import is_being_prop
except ModuleNotFoundError:
    from provider_contract_boundary import is_being_prop
try:
    from tools import render_style as _render_style
except ModuleNotFoundError:
    import render_style as _render_style
try:
    from tools.prompt_shot_scope_policy import active_for as shot_scope_active_for
except ModuleNotFoundError:
    from prompt_shot_scope_policy import active_for as shot_scope_active_for
try:
    from tools import spatial_dialogue_contract
except ModuleNotFoundError:
    import spatial_dialogue_contract  # type: ignore
try:
    from tools import camera_grammar_policy as _cgp
except ModuleNotFoundError:
    import camera_grammar_policy as _cgp  # type: ignore


SCHEMA = "qingshan.minimax_h3_provider_renderer.v2_english_machine_dialogue_tags"
try:
    from tools.editorial_pacing_contract import delivery_clause, content_window_clause
except ModuleNotFoundError:
    from editorial_pacing_contract import delivery_clause, content_window_clause
ANTI_TEXT = (
    "TEXT-FREE FRAME: dialogue exists only as synchronized native speech; never render captions, "
    "subtitles, letters, numbers, punctuation, dialogue boxes, labels, signs, UI, logos, or watermarks"
)


_MOTION_MAPPING = {
    "STATIC": "locked camera", "LOCKED": "locked camera",
    "DOLLY": "one short dolly move", "PAN": "one short pan",
    "TRUCK": "one short lateral truck", "TRACK": "one short lateral track",
    "TRACKING": "one motivated axial follow",
    "CRANE": "one motivated vertical move", "TILT": "one motivated tilt",
    "ARC": "one motivated arc move",
}


def _optical(plan: dict[str, Any]) -> str:
    optical = []
    if plan.get("lens_mm"):
        optical.append(f"estimated {int(plan['lens_mm'])}mm focal length")
    shutter = {
        "NATURAL_MOTION_CLARITY": "natural real-time motion with clear contours",
        "CRISP_ACTION_DIRECTION": "crisp action direction and readable contact without long trails",
        "DIRECTIONAL_ACTION_BLUR": "slight directional blur only on fast-moving limbs while identities remain clear",
    }.get(str(plan.get("shutter_visual_intent") or ""))
    if shutter:
        optical.append(shutter)
    dof = {
        "DEEP_SPATIAL_READABILITY": "deep enough focus to read subjects, contact path, and spatial relation",
        "BALANCED_SUBJECT_SPACE": "balanced depth of field preserving essential space",
        "CONTROLLED_SUBJECT_SEPARATION": "controlled subject separation without blurring the opponent or key prop",
    }.get(str(plan.get("depth_of_field_intent") or ""))
    if dof:
        optical.append(dof)
    if plan.get("atmosphere_intent"):
        optical.append(f"authorized atmosphere effect only: {plan['atmosphere_intent']}")
    if plan.get("effect_intent"):
        optical.append(f"authorized visual effect only: {plan['effect_intent']}")
    return "; " + "; ".join(optical) if optical else ""


def _camera_grammar_clause(plan: dict[str, Any]) -> str:
    """CAMERA_GRAMMAR_V1 film-grammar wording, only for plans stamped camera_grammar (else "")."""
    if plan.get("camera_grammar") != "CAMERA_GRAMMAR_V1":
        return ""
    if str(plan.get("motion_family") or "STATIC").upper() in {"STATIC", "LOCKED"}:
        # the camera lock itself is FIXED_CAMERA_POSITION (provider-expert wording, 2026-10-26); this only
        # keeps the action inside the frame instead of restating the lock
        return "; the action plays inside the frame" + _close_dof_clause(plan)
    return ("; a motivated move: it starts with the action, settles on the end framing and holds; never sweep across "
            "empty space" + _close_dof_clause(plan))


def _close_dof_clause(plan: dict[str, Any]) -> str:
    """Shallow depth of field on close scales (2026-11-23 Bilibili benchmark); an authored depth intent wins."""
    if plan.get("depth_of_field_intent"):
        return ""
    if _cgp.normalise_scale(plan.get("shot_scale")) not in _cgp.CLOSE_SCALES:
        return ""
    return "; " + _cgp.SHALLOW_DOF_EN


# ---------------------------------------------------------------------------
# CAMERA_GRAMMAR_V1 director block (docs/knowledge/H3_SCRIPT_ADAPTATION_GUIDE.md): named roster,
# wardrobe and creature looks in words, no extras, object inserts without people, no boilerplate
# framing.  Only for units whose camera plans carry the camera_grammar stamp (build_nalu_preproduction
# stamps them when camera_grammar_policy.active(contract, episode)); other units render byte-identically.
# ---------------------------------------------------------------------------
_PROVIDER_RUNE_LIMIT = 10_000  # = video_prompt_compiler.PROVIDER_PROMPT_RUNE_LIMIT (importing it would cycle)
_BOILERPLATE_FRAMING = re.compile(
    r"^(?:the )?framing (?:changes|moves|follows) with the camera(?: motion| move| movement)?$", re.IGNORECASE)
_NO_TRANSFER = ("Each subject wears only its own clothing; never transfer clothing, collars, hands or "
                "materials between subjects")
_NO_EXTRAS = ("No other people, figures, silhouettes, hands or body parts appear anywhere in frame, "
              "including the background and frame edges")
_AUDIO_TIMBRE_ONLY = "Each @Audio reference supplies timbre only; never speak or echo its words"
_NO_NATIVE_MUSIC = "No background music, score or soundtrack in this clip; only dialogue, foley and ambience"
# MiniMax-H3 provider-expert wording (line owner 2026-10-26, lab Holmes E04: 6-8 s units with a short line made H3
# invent garbled speech and pan away).  CAMERA_GRAMMAR_V1 units only; shared with h3_director_prompt_v2.
NO_VOICE_SILENT = "This shot has no dialogue, no voice-over, no narration and no human voice; nobody speaks."
ONLY_THIS_LINE = ("Only this one line is spoken, once; before and after it there is no other dialogue, voice-over, "
                  "narration or human voice.")
ONLY_THESE_LINES = ("Only these lines are spoken, each once, in order; before, between and after them there is no "
                    "other dialogue, voice-over, narration or human voice.")
ONE_TAKE = "One continuous take from the first frame to the last, no cuts or splices."
FIXED_CAMERA_POSITION = "Fixed camera position: no push in, no pull out, no pan, no tilt, no tracking."
NO_DUPLICATE_PEOPLE = ("Never show two people with identical appearance, clothing or accessories; no clones, no twins, "
                       "no duplicate of any person \u2014 each person appears exactly once in the frame.")
#: Live-action skin / hair finish (line owner 2026-11-20, KO E01 on device …0080: from one unit to the next the lead's
#: face turned glossy and sweaty with wet-looking hair and crunchy over-sharpened texture -- H3 re-sharpens the
#: compressed tail frame it starts from).  CAMERA_GRAMMAR_V1 (stamped) live-action units with people only, like the
#: time-of-day line (unstamped prompts stay byte-identical); skipped for anime and whenever the unit's own text makes
#: skin or hair wet (rain, sweat, water, tears ...).
#: MATTE_SKIN_V2 (2026-12-11): "no specular highlights anywhere on the face" (render_style.MATTE_SKIN_VERSION).
SKIN_FINISH_NEGATIVE = ("No oily, glossy or sweaty skin sheen, no specular highlights anywhere on the face and no "
                        "wet-looking hair: matte natural skin texture and dry hair, no over-sharpened skin")
_WET_CUES = re.compile(
    r"\b(?:rain\w*|drizzl\w*|downpour|storm\w*|wet\w*|soak\w*|drench\w*|sweat\w*|perspir\w*|water\w*|swim\w*|"
    r"bath\w*|shower\w*|pool|river|lake|sea|ocean|splash\w*|tears|teary|cry|crying|cries|weep\w*|sob\w*|"
    r"oily|greas\w*|glisten\w*|steam\w*|sauna|exhaust\w*|panting|drip\w*|snow\w*|dew)\b"
    r"|雨|汗|湿|淋|泪|哭|浴|泳|落水|泼水|水中|入水|빗물|비가|비를|소나기|땀|젖은|젖어|눈물|울음|우는|濡|涙|泣",
    re.IGNORECASE,
)


#: Anime counterpart (line owner 2026-11-20, JA-01 anime E01: "the picture turning oily still happens" in anime):
#: H3 drifts cel-shaded skin and hair toward glossy 3D-style highlights down a tail chain.  Anime units with people
#: only, skipped on the same wet cues as the live-action clause.
ANIME_FINISH_NEGATIVE = ("No glossy, oily or wet-looking shine on skin or hair and no 3D-rendered skin shading: flat "
                         "matte cel shading with clean two-tone shadows")


def anime_finish_negative(look: Any = None) -> str:
    """ANIME_FINISH_NEGATIVE (jp_tv_anime, verbatim) or its wording for another anime-family look (us_tv_cartoon:
    flat matte cartoon colours with thick clean outlines, no cel-shading sheen)."""
    return _render_style.look_text("ANIME_FINISH_NEGATIVE", look) if _render_style.is_us_cartoon(look) else ANIME_FINISH_NEGATIVE


#: line owner 2026-11-25 ("AI face"): texture negatives for stamped live-action units (zero credits, no gate)
TEXTURE_NEGATIVE_PEOPLE = ("No plastic skin texture, over-processed HDR, oversaturated colour, exaggerated mouth "
                           "shapes or teeth-baring speech")
TEXTURE_NEGATIVE_NO_PEOPLE = "No over-processed HDR or oversaturated colour"
#: a unit that really shows two or more people: one count line instead of extra-person / crowd negatives
CHARACTER_COUNT_NEGATIVE = "No unscripted change in the character count"


def _frame_aspect():
    """tools/frame_aspect (episode frame aspect, 2026-12-02); importable from the engine root or tools/."""
    try:
        from tools import frame_aspect as _fa  # noqa: PLC0415
    except ImportError:
        import frame_aspect as _fa  # type: ignore  # noqa: PLC0415
    return _fa


def shot_prop_names_en(unit: dict[str, Any]) -> list[str]:
    """English names of the objects (not beings) the unit's specs declare: never forbidden by its own negatives."""
    names: list[str] = []
    for spec in unit.get("ordered_prompt_specs") or []:
        for row in spec.get("props") or []:
            if not isinstance(row, dict) or is_being_prop(row):
                continue
            names += [v for v in (_plain_en(row.get("english_name"), 80), _plain_en(row.get("prop"), 80)) if v]
    return list(dict.fromkeys(names))


def authored_negatives(unit: dict[str, Any], plan: dict[str, Any], values: Any, *, count: bool) -> list[str]:
    """The contract's / profile's authored negatives for a stamped unit: a term naming a prop the unit needs is
    dropped, and (``count``: the live-action contract list) a unit with two or more people trades extra-person /
    crowd terms for one character count line (render_style.filter_negatives).  Unstamped units: unchanged."""
    rows = [str(v) for v in values or [] if str(v or "").strip()]
    if not director_active(unit, plan):
        return rows
    people = _director_subjects(unit, plan)[0] if count else []
    return _render_style.filter_negatives(rows, prop_names=shot_prop_names_en(unit), multi_person=len(people) >= 2,
                                          lang="en", count_term=CHARACTER_COUNT_NEGATIVE)


def anime_finish_applies(unit: dict[str, Any], plan: dict[str, Any], *, anime: bool, has_people: bool) -> bool:
    """True when the anime skin / hair finish clause belongs in this unit's negative constraints."""
    return bool(anime and has_people and not _wet_beat(unit, plan))


def skin_finish_applies(unit: dict[str, Any], plan: dict[str, Any], *, anime: bool, has_people: bool) -> bool:
    """True when the live-action skin / hair finish clause belongs in this unit's negative constraints."""
    if anime or not has_people:
        return False
    return not _wet_beat(unit, plan)


def _wet_beat(unit: dict[str, Any], plan: dict[str, Any]) -> bool:
    """True when the unit's own text makes skin or hair wet (rain, sweat, water, tears ...)."""
    contract = unit.get("h3_provider_english_contract") or {}
    texts = [contract.get("space_weather_fact"), contract.get("identity_prop_fact"),
             contract.get("persistent_state_lock"), *(contract.get("shot_state_locks") or []),
             json.dumps(contract.get("beats") or [], ensure_ascii=False),
             json.dumps(plan.get("beats") or [], ensure_ascii=False),
             json.dumps((plan.get("action_ir") or {}).get("causal_chains") or [], ensure_ascii=False),
             json.dumps(_specs_without_timeline(unit.get("ordered_prompt_specs") or []), ensure_ascii=False)]
    return bool(_WET_CUES.search(" ".join(str(t or "") for t in texts)))


def _specs_without_timeline(specs: Any) -> Any:
    """The specs minus the compiled micro-performance (its grief beat says "without tears" -- not a wet beat) and
    minus the scene environment of the 脑补 block (E27: "eave water drips on the stone" wets no skin or hair; a
    stakes / detail / business text that does wet someone still counts)."""
    out = []
    for spec in specs if isinstance(specs, list) else []:
        perf = ((spec.get("action") or {}).get("performance") if isinstance(spec, dict) else None)
        if isinstance(perf, dict) and "timeline" in perf:
            spec = {**spec, "action": {**spec["action"], "performance": {k: v for k, v in perf.items()
                                                                          if k != "timeline"}}}
        visual = spec.get("visual") if isinstance(spec, dict) else None
        if isinstance(visual, dict) and ("environment" in visual or "environment_en" in visual):
            spec = {**spec, "visual": {k: v for k, v in visual.items() if k not in ("environment", "environment_en")}}
        out.append(spec)
    return out


_WARDROBE_FIELDS = ("silhouette", "outer_layer", "inner_layer", "primary_color", "material", "footwear", "accessory")


REFERENCE_SHEET_MARK = "__MULTIVIEW_REFERENCE_SHEET"


#: Identity line for a face-crop transport: face only, costume from the opening frame and wardrobe text.
FACE_ONLY_LOCK = "face crop: lock face, age and hair only; wardrobe and headwear from {first}, never from this crop"
#: The same lock when no reference image in this unit shows the character in wardrobe (E15 2026-11-06:
#: VU-004/016/024 carry Qinming only as a face crop while @Image1 is the start keyframe of a unit whose
#: opening frame shows Fuentao alone; "wardrobe from @Image1" pointed at the wrong man's clothes).
FACE_ONLY_LOCK_TEXT_ONLY = ("face crop: lock face, age and hair only; wardrobe and headwear follow the written "
                            "wardrobe description for this character, never this crop")


def appearance_anchor_line(unit: dict[str, Any], plan: dict[str, Any], *, compact: bool = False) -> str:
    """E12 2026-10-31 (Roger「1」): H3 drifted older characters' faces and costumes mid-clip even with identity
    references bound.  A contract character carrying ``appearance_anchor_en`` gets its fixed look stated once,
    right after the TEXT-FREE rule, for every character bound in this unit; absent anchors render nothing.

    Line owner 2026-11-25 ("AI face"): a stamped (CAMERA_GRAMMAR_V1) prompt never re-describes a face, skin or look
    -- the reference image locks identity and a written look competes with it -- so there ``appearance_anchor_en``
    is not rendered, only the weapon lock (a prop) is.  Unstamped units keep the earlier line byte-identically."""
    labels = _entity_labels(unit, plan)
    if not director_active(unit, plan):
        return _legacy_appearance_anchor_line(unit, labels, compact=compact)
    rows = []
    for entity in unit.get("character_entities") or []:
        cid = str(entity.get("character_id") or "")
        # Weapon lock (K172 recovery, Roger 2026-11-07): the same weapon description for a character in
        # every unit, kept even in compact mode (E15 VU-019: the curved-back sabre became a straight sword
        # mid-clip).
        weapon = str(entity.get("weapon_lock_en") or "").strip().rstrip(".")
        if cid in labels and weapon:
            rows.append(f"{labels[cid]}'s weapon = {weapon}")
    if not rows:
        return ""
    return "Same weapon in every frame: " + "; ".join(rows) + "."


def _legacy_appearance_anchor_line(unit: dict[str, Any], labels: dict[str, str], *, compact: bool) -> str:
    """The pre-2026-11-25 look line (appearance anchor + weapon), kept for unstamped units only."""
    rows = []
    for entity in unit.get("character_entities") or []:
        cid = str(entity.get("character_id") or "")
        anchor = str(entity.get("appearance_anchor_en") or "").strip().rstrip(".")
        if compact:
            anchor = ", ".join(part.strip() for part in anchor.split(",")[1:3]) or anchor
        weapon = str(entity.get("weapon_lock_en") or "").strip().rstrip(".")
        if cid in labels and anchor:
            rows.append(f"{labels[cid]} = {anchor}" + (f", weapon: {weapon}" if weapon else ""))
    if not rows:
        return ""
    return "Same look in every frame: " + "; ".join(rows) + "."


def face_crop_wardrobe_source(unit: dict[str, Any], refs: list[Any], index: int,
                              entity_id: str, entity_label: str, face_only: set[str]) -> str:
    """The image a face-crop identity line may point at for wardrobe, or "" when none shows the character.

    E15 2026-11-06 (S6 prompt finalization, VU-004/016/024): the face-crop clause hardcoded "@Image1",
    but a unit whose opening frame shows only the OTHER declared character names an image with no
    garment of this character in it, so the model could dress him in the other man's costume.  The
    opening frame counts only when the unit's start-frame contract says this character is in it.
    """
    start = unit.get("start_frame_semantic_contract")
    if isinstance(start, dict):
        shown = {str(name).strip() for name in start.get("required_visible_characters") or []}
        names = {str(name).strip() for name in (entity_label, entity_id) if str(name or "").strip()}
        canonical = str((unit.get("character_names") or {}).get(entity_id) or "").strip()
        if canonical:
            names.add(canonical)
        plain = {re.sub(r"^the\s+", "", name.casefold()) for name in names}  # "the lead" is Lead (0430 E01)
        if shown & names or str(entity_id) in shown \
                or plain & {re.sub(r"^the\s+", "", name.casefold()) for name in shown}:
            return "@Image1"
    elif not entity_id:
        return "@Image1"
    for other_index, raw in enumerate(refs, 1):
        if other_index == index or other_index == 1:
            continue
        other = raw if isinstance(raw, dict) else {"path": str(raw)}
        if str(other.get("path") or "") in face_only:
            continue
        if str(other.get("entity_id") or "").strip() == entity_id:
            return f"@Image{other_index}"
    return ""


def face_only_identity_paths(unit: dict[str, Any]) -> set[str]:
    """Reference paths the compiler input declares as face crops (verified PIXEL_CROP transports)."""
    return {str(p) for p in unit.get("face_only_identity_references") or []}


def is_reference_sheet(ref: dict[str, Any]) -> bool:
    """A CAMERA_GRAMMAR_V1 multi-view character sheet (lines/nalu/runtime/tools/character_reference_sheet.py)."""
    return REFERENCE_SHEET_MARK in str(ref.get("path") or "").rsplit("/", 1)[-1]


def reference_sheet_clause(entity: str) -> str:
    # JA-01 E04 VU-007 (2026-11-21): H3 drew the whole sheet (inset close-up + three full bodies) as the picture --
    # the sheet is identity evidence only, never something to show
    return (f"a character sheet of one person: {entity}'s face close-up and full-body front, side and back views "
            f"in the same clothes; these are views of a single person, render {entity} only once; the sheet is for "
            f"identity only, never show the sheet, its turnaround views, a face close-up inset or extra copies of "
            f"{entity} in the picture")


def director_active(unit: dict[str, Any], plan: dict[str, Any]) -> bool:
    rows = [plan.get("camera_plan"), unit.get("camera_plan"),
            *[spec.get("camera_plan") for spec in unit.get("ordered_prompt_specs") or []]]
    for row in [*(plan.get("per_shot_camera_plans") or []), *(unit.get("per_shot_camera_plans") or [])]:
        rows += [row, row.get("camera_plan")] if isinstance(row, dict) else []
    return any(isinstance(row, dict) and row.get("camera_grammar") == "CAMERA_GRAMMAR_V1" for row in rows)


def _plain_en(value: Any, limit: int = 220) -> str:
    text = " ".join(str(value or "").split()).strip().rstrip(".;,")
    if not text or _CJK.search(text):
        return ""
    return text if len(text) <= limit else text[:limit].rsplit(" ", 1)[0].rstrip(",;")


#: WARDROBE_STATE_IN_ROSTER_V1 (ROAN E01 VU-009, 2026-12-16): the lead takes her raincoat off mid-scene; the keyframe and
#: DIRECTOR_PROMPT_V2 followed prompt_spec.wardrobe_state_overrides, this renderer still wrote "wears ... raincoat" and
#: locked the wardrobe to a character sheet that shows it.
WARDROBE_STATE_LOCK = ("lock this entity's face, age, hair and body only; this reference shows earlier clothes, which are "
                       "not worn now: wardrobe follows {source}, never this reference")


def wardrobe_state_override(unit: dict[str, Any], entity_id: str, name: str = "") -> str:
    """The raw per-shot wardrobe state of a person ('' = the base wardrobe): the first shot of the unit that casts
    this person decides, as in DIRECTOR_PROMPT_V2."""
    for spec in unit.get("ordered_prompt_specs") or []:
        for member in spec.get("cast") or []:
            cid, who = str(member.get("character_id") or ""), str(member.get("character") or "")
            if not ((entity_id and cid == entity_id) or (name and who == name)):
                continue
            rows = spec.get("wardrobe_state_overrides")
            rows = rows if isinstance(rows, dict) else {}
            return str(rows.get(cid) or rows.get(who) or "").strip()
    return ""


def wardrobe_state_lock(unit: dict[str, Any], refs: list[Any], index: int, entity_id: str, entity_label: str) -> str:
    """The identity lock of a reference whose clothes the unit's wardrobe state replaces; '' = the normal lock."""
    if index == 1 or not entity_id or not wardrobe_state_override(unit, entity_id):
        return ""
    shown = face_crop_wardrobe_source(unit, refs, index, entity_id, entity_label, set()) == "@Image1"
    return WARDROBE_STATE_LOCK.format(source=("@Image1 and " if shown else "") + "the written wardrobe description")


def _director_subjects(
    unit: dict[str, Any], plan: dict[str, Any],
) -> tuple[list[tuple[str, str]], list[tuple[str, str]], list[str]]:
    """(people [(label, wardrobe)], beings [(label, look)], plain prop labels) of the unit, English only."""
    labels = _entity_labels(unit, plan)
    wardrobe = {}
    for row in (unit.get("wardrobe_contract") or {}).get("characters") or []:
        desc = _plain_en(row.get("authored_description")) or _plain_en(
            ", ".join(v for v in (_plain_en(row.get(k), 80) for k in _WARDROBE_FIELDS) if v)
        )  # never appearance_ch1: the reference image owns the face and look (line owner 2026-11-25)
        for key in (row.get("character_id"), row.get("character")):
            if key:
                wardrobe.setdefault(str(key), desc)
    people: dict[str, str] = {}
    beings: dict[str, str] = {}
    props: list[str] = []
    for spec in unit.get("ordered_prompt_specs") or []:
        for member in spec.get("cast") or []:
            if str(member.get("face_visibility") or "") == "OFFSCREEN_VOICE_ONLY":
                continue
            cid = str(member.get("character_id") or "")
            label = labels.get(cid) or _plain_en(member.get("character"), 80)
            if label and label not in people:
                name = str(member.get("character") or "")
                state = wardrobe_state_override(unit, cid, name)
                # a state the prompt cannot say in English still retires the base wardrobe (never the wrong clothes)
                people[label] = _plain_en(state, 320) if state else wardrobe.get(cid) or wardrobe.get(name) or ""
        for row in spec.get("props") or []:
            label = _plain_en(row.get("english_name") or row.get("prop"), 80)
            if not label and is_being_prop(row):
                # a Chinese-named being (醉狐) still needs an English name: fall back to its machine id (PROP-FOX → Fox)
                label = re.sub(r"[^A-Za-z0-9]+", " ", re.sub(r"^(PROP|OBJ|SET|CREATURE|BEING)-", "",
                                                              str(row.get("prop_id") or ""))).strip().title()
            if not label:
                continue
            if not is_being_prop(row):
                props += [label] if label not in props else []
                continue
            card = row.get("creature_card") or {}
            gait = {"biped": "moves upright on two legs", "quadruped": "moves on four legs",
                    "slithering": "has no legs and slithers along the ground", "flying": "flies on its wings"}.get(
                str(card.get("locomotion") or "").strip().lower(), "")
            eyes = _plain_en(card.get("eye_color"), 60)
            look = [_plain_en(row.get("note")), gait,
                    f"eyes: {eyes}" if eyes and eyes.lower() not in {"none", "n/a", "no eyes"} else ""]
            beings.setdefault(label, "; ".join(v for v in look if v))
    return list(people.items()), list(beings.items()), props


def _director_roster(people: list[tuple[str, str]], beings: list[tuple[str, str]], *, crowd: bool,
                     compact: bool, changed: frozenset[str] | set[str] = frozenset()) -> str:
    names = [label for label, _ in people] + [label for label, _ in beings]
    if not names:
        return ""
    joined = names[0] if len(names) == 1 else ", ".join(names[:-1]) + " and " + names[-1]
    parts = [("Named subjects: " if crowd else "The only subjects in this clip are ") + joined]
    parts += [f"{label} wears {desc}" for label, desc in people
              if desc and (not compact or label in changed)]  # a changed state is in no reference: never trimmed
    parts += [f"{label} is a non-human subject, not a prop" + (f": {look}" if look and not compact else "")
              for label, look in beings]
    if len(names) > 1:
        parts.append(_NO_TRANSFER)
    if not crowd:
        parts.append(_NO_EXTRAS)
    return "cast_roster: " + ". ".join(parts) + "."


LOCKED_DIALOGUE_POLICY_ID = "LOCKED_DIALOGUE_CAMERA_V1"
SINGLE_DIRECTION_CLAUSE = ("execute the declared move once, in one direction only, then hold; the camera never "
                           "reverses, oscillates or drifts back")
#: Combat units (COMBAT_UNIT_DIRECTION_V1, Roger 2026-11-07 E15 重投复审): the same single-direction rule
#: without "then hold" — a fight unit must never be told to stop; the move simply ends on its end framing.
SINGLE_DIRECTION_CLAUSE_COMBAT = ("execute the declared move once, in one direction only; the camera never "
                                  "reverses, oscillates or drifts back")


def _combat_plan(plan: dict[str, Any] | None) -> bool:
    return bool((plan or {}).get("combat_execution_required"))
#: KO E05 2026-11-21 (camera wobble: the set moved with the actor): a locked plan also states the stillness of the set
TRIPOD_CLAUSE = ("The camera is on a tripod for the whole take: the background and the frame stay perfectly still and "
                 "only the people move")
NO_SPEECH_BEAT_CLAUSE = "No speech in this beat: {who} keeps the mouth closed, no voice, no murmur, no breath words."
# E14 2026-11-16 (fleet 1037, VU-001): a silent shot whose scripted action IS a mouth action ("opens her mouth in a
# large yawn") was also told "every visible person keeps the mouth closed for the entire clip" -- two instructions
# that cannot both hold.  When the translated action text names such an action the no-speech rule keeps forbidding
# speech and lip movement for words, and exempts exactly that scripted action.
_SILENT_MOUTH_ACTION = re.compile(
    r"\b(?:yawn\w*|gasp\w*|laugh\w*|scream\w*|cough\w*|sneez\w*|chew\w*|bit(?:e|es|ing)|eat(?:s|ing)?|"
    r"drink(?:s|ing)?|sip(?:s|ping)?|kiss(?:es|ing)?|lick(?:s|ing)?|"
    r"opens?\s+(?:(?:her|his|their|its|the)\s+)?mouth|mouth\s+(?:falls?|drops?|hangs?|gapes?)\s+open|"
    r"open[- ]mouthed|jaw\s+drops?)\b", re.I)
MOUTH_ACTION_EXEMPTION = "the mouth opens only for the scripted non-speech action described in the action beats"
NO_SPEECH_BEAT_MOUTH_ACTION_CLAUSE = (
    "No speech in this beat: {who} forms no words, no voice, no murmur, no breath words; " + MOUTH_ACTION_EXEMPTION + ".")


def _strings(value: Any) -> list[str]:
    if isinstance(value, str):
        return [value]
    if isinstance(value, dict):
        return [text for item in value.values() for text in _strings(item)]
    if isinstance(value, (list, tuple)):
        return [text for item in value for text in _strings(item)]
    return []


def scripted_mouth_action(translated: Any) -> bool:
    """True when the provider-language action text scripts a non-speech mouth action (yawn, bite, gasp...)."""
    return any(_SILENT_MOUTH_ACTION.search(text) for text in _strings(translated))
SHORT_LINE_CLAUSE = "Deliver this short line unhurried, over at least one full second, with a natural pause before and after it."
SHORT_LINE_MAX_CHARS = 4
#: the same ~1 s short line in Japanese characters / Korean syllables (lang_profile rates 6.0 / 5.0 vs zh 4.2);
#: Spanish counts words (2.9 words/s: three words ~1 s)
SHORT_LINE_MAX_UNITS = {"ja": 6, "ko": 5, "es": 3}
#: one Spanish word (accented letters inside the word): the short-line count of an es line
_ES_WORD = re.compile(r"[A-Za-z\u00c0-\u00d6\u00d8-\u00f6\u00f8-\u00ff0-9]+(?:['\u2019][A-Za-z\u00c0-\u00d6\u00d8-\u00f6\u00f8-\u00ff0-9]+)*")


def _locked_dialogue_plan(plan: dict[str, Any] | None) -> bool:
    return str((plan or {}).get("camera_policy") or "").strip().upper() == LOCKED_DIALOGUE_POLICY_ID


#: craft_profile BILI_V1 (CHANGE_SPEC WP3): the scene's one slow push-in, placed by director_pass on the writer's
#: hardest line (camera_plan.bili_slow_push_in); only plans carrying the marker render it
BILI_PUSH_IN_MARK = "bili_slow_push_in"
BILI_PUSH_IN_CLAUSE = ("one slow, steady push-in toward the speaker, about 10 % closer over the whole shot, in one "
                       "direction only, then hold; the camera never pulls back, pans or drifts")


def _camera(plan: dict[str, Any], *, combat: bool = False) -> str:
    """Legacy unit camera line (gate off).  Kept byte-identical for plans outside LOCKED_DIALOGUE_CAMERA_V1."""
    family = str(plan.get("motion_family") or "STATIC").upper()
    direction = str(plan.get("motion_direction") or "NONE").upper()
    scale = str(plan.get("shot_scale") or "MEDIUM").upper()
    suffix = _optical(plan) + _camera_grammar_clause(plan)
    if plan.get(BILI_PUSH_IN_MARK):
        return f"shot scale={scale}; {BILI_PUSH_IN_CLAUSE}{suffix}"
    if _locked_dialogue_plan(plan):
        # Roger 2026-10-30 (E12 item 2): a locked plan is a tripod, never "execute the move once"; a moving
        # plan moves once in one direction (E12: 20/53 units carried a built-in reversal)
        if family in {"STATIC", "LOCKED"}:
            return f"shot scale={scale}; {FIXED_CAMERA_POSITION} {TRIPOD_CLAUSE}{suffix}"
        clause = SINGLE_DIRECTION_CLAUSE_COMBAT if combat else SINGLE_DIRECTION_CLAUSE
        return f"shot scale={scale}; {_MOTION_MAPPING.get(family, family)}; direction={direction}; {clause}{suffix}"
    return f"shot scale={scale}; {_MOTION_MAPPING.get(family, family)}; direction={direction}; execute the declared move once{suffix}"

# ---------------------------------------------------------------------------
# Shot-scope upgrade (configs/PROMPT_SHOT_SCOPE_POLICY_V1.json).  Everything
# below is consulted only when ``shot_scope_active(unit, plan)`` is True; with
# the gate off the renderer output is byte-identical to the legacy path.
# ---------------------------------------------------------------------------

SHOT_SCOPE_SCHEMA = "qingshan.h3_shot_scope.v1_entity_beat_bound"
#: CJK that must never leak into the English machine prose: Han, kana and Hangul (ja / ko literals, 2026-11-18)
_CJK = re.compile(r"[㐀-鿿\u3041-\u3096\u30a1-\u30fa\uac00-\ud7a3]")
_BODY_PART_WORDS = {
    "HAND": "hand", "HANDS": "hands", "PAW": "paw", "PAWS": "paws",
    "ARM": "arm", "ARMS": "arms", "LEG": "legs", "LEGS": "legs",
    "FOOT": "foot", "FEET": "feet", "TAIL": "tail", "BACK": "back",
    "TORSO": "torso", "SHOULDER": "shoulder", "SHOULDERS": "shoulders",
}
_PART_ONLY = re.compile(r"([A-Z]+(?:_AND_[A-Z]+)*)_ONLY(?:_FACE_OUT_OF_FRAME)?")
_VISIBILITY_FIELDS = ("visible_body_range", "visible_extent", "face_visibility")
#: OTS_LISTENER_V1 (line owner 2026-11-23): a dialogue unit may show the non-speaking listener as an
#: over-the-shoulder foreground figure (back of the head and one shoulder, face never shown).  The writer
#: declares it as BACK_OF_HEAD_ONLY / BACK_OF_HEAD_OTS / OTS_LISTENER (or BACK_AND_SHOULDERS_ONLY for a
#: listener in a beat with a visible speaker, PR #306).  "HEAD" is no body-part word, so before this
#: those markers were ignored and the listener was rendered as a fully visible person (two front faces).
OTS_PART = "back of the head and one shoulder, over-the-shoulder"
_OTS_MARKER = re.compile(r"(?:^|_)(?:OTS|BACK_OF_(?:THE_)?HEAD)(?:_|$)")
_OTS_BACK_PARTS = {"back and shoulders", "back and shoulder", "shoulders and back", "shoulder and back"}
_CUT_TRANSITION_MODES = {"MOTIVATED_CUT", "REACTION_CUT", "MATCH_CUT", "HARD_CUT"}
_CONTINUOUS_TRANSITION_MODES = {
    "CONTINUOUS_ACTION", "CAMERA_REFRAME", "PAN_REVEAL", "OCCLUSION_REVEAL", "CONTINUOUS_MOVE",
}
_CAMERA_TEXT_FIELDS = ("start_framing", "end_framing", "follow_subject", "subject_to_keep")


def shot_scope_active(unit: dict[str, Any], plan: dict[str, Any] | None = None) -> bool:
    """The single per-episode/per-model switch, read from the shared policy."""
    episode = unit.get("episode") or unit.get("unit_id") or (plan or {}).get("unit_id")
    return shot_scope_active_for(episode, unit.get("model") or "MiniMax-H3")


def partial_visibility_part(value: Any) -> str | None:
    """Return the visible part for an explicit partial-visibility marker.

    ``None`` means "not a partial declaration" (including a missing value, which
    must never be read as a face prohibition).  ``""`` means the face is declared
    out of frame without naming the visible part.
    """
    raw = str(value or "").strip().upper()
    if not raw:
        return None
    if is_ots_visibility(raw):
        return OTS_PART
    if raw == SOFT_PROFILE:
        return SOFT_PROFILE_PART
    match = _PART_ONLY.fullmatch(raw)
    if match:
        tokens = match.group(1).split("_AND_")
        if any(token in _BODY_PART_WORDS for token in tokens):
            return " and ".join(_BODY_PART_WORDS.get(token, token.lower()) for token in tokens)
    if "FACE_OUT_OF_FRAME" in raw:
        return ""
    return None


#: craft_profile BILI_V1 (CHANGE_SPEC WP3): a listener in frame as a soft-focus profile at the frame edge (the
#: fallback when an OTS back-of-head listener ghosts).  Only a cast row that declares SOFT_PROFILE renders it.
SOFT_PROFILE = "SOFT_PROFILE"
SOFT_PROFILE_PART = "soft-focus profile at the frame edge"


#: craft_profile BILI_V1 (WP3 lab 2026-11-24, unit i: a speaker seated in the start frame stood up mid-line, unprompted):
#: unless the beats ask for a posture change, every person keeps the posture of the first frame
POSTURE_HOLD = ("Everyone keeps the posture of the first frame for the whole clip: whoever is seated stays seated, "
                "whoever stands stays standing; nobody stands up, sits down, kneels or walks away")
_POSTURE_CHANGE = re.compile(
    r"\b(?:stand(?:s|ing)? up|stood up|rise[sn]?|rising|rose|get(?:s|ting)? up|got up|sit(?:s|ting)? down|sat down|"
    r"take(?:s)? a seat|kneel(?:s|ing)?|knelt|crouch(?:es|ing|ed)?|squat(?:s|ting)?|lie(?:s)? down|lay down|"
    r"walk(?:s|ing|ed)?|step(?:s|ping|ped)?|stride(?:s)?|strode|enter(?:s|ing|ed)?|leave(?:s)?|left the|exit(?:s|ing)?|"
    r"turn(?:s|ing|ed)? (?:and walk|away and)|jump(?:s|ed)?|fall(?:s)?|fell|collapse(?:s|d)?)\b", re.IGNORECASE)


def posture_hold_sentence(texts: list[str]) -> str:
    """POSTURE_HOLD, or '' when the unit's own beats change someone's posture or position."""
    return "" if _POSTURE_CHANGE.search(" ".join(t for t in texts if t)) else POSTURE_HOLD


def soft_profile_clause(label: str) -> str:
    """The one canonical soft-profile listener sentence (no trailing period)."""
    return (f"{label} is in the foreground at the frame edge, seen in profile and slightly out of focus, listening; "
            f"{label}'s mouth stays closed; {label} does not speak")


def is_ots_visibility(value: Any) -> bool:
    """True for an explicit over-the-shoulder / back-of-head marker (BACK_OF_HEAD_ONLY, BACK_OF_HEAD_OTS,
    OTS_LISTENER, ..._OTS).  BACK_AND_SHOULDERS_ONLY is a plain partial part; it becomes OTS
    only for a non-speaking listener in a beat with a visible speaker (``beat_visibility_scopes``)."""
    return bool(_OTS_MARKER.search(str(value or "").strip().upper()))


def final_framing_two(spec: Any) -> bool:
    """DIRECTOR_TWO_SHOT_OTS_CLEANUP (US cartoon "Ransom of Red Chief" E01 2026-12-15, VU-009 35.8 s / VU-017
    71.5 s: the same person twice in frame): True when the director's final framing of this prompt spec is a
    two-shot (``director.shot_grammar.framing == "TWO"``) -- such a shot never gets an over-the-shoulder clause."""
    if not isinstance(spec, dict):
        return False
    grammar = (spec.get("director") or {}).get("shot_grammar") if isinstance(spec.get("director"), dict) else None
    return isinstance(grammar, dict) and str(grammar.get("framing") or "").strip().upper() == "TWO"


def ots_clause(label: str) -> str:
    """The one canonical over-the-shoulder listener sentence (no trailing period)."""
    return (f"{label} is seen from behind in the foreground, over-the-shoulder: only the back of {label}'s head "
            f"and one shoulder, slightly out of focus, at the frame edge; {label}'s face is never shown; "
            f"{label} does not speak")


def _english_label(value: Any) -> str:
    label = str(value or "").strip()
    return "" if not label or _CJK.search(label) else label


def _entity_labels(unit: dict[str, Any], plan: dict[str, Any]) -> dict[str, str]:
    labels: dict[str, str] = {}
    sources = [
        *((unit.get("provider_scope_projection") or {}).get("reference_identity_bindings") or []),
        *(unit.get("reference_image_sequence") or []),
        *((plan.get("h3_crossmodal_speaker_binding") or {}).get("bindings") or []),
    ]
    for row in sources:
        cid = str(row.get("entity_id") or row.get("character_id") or "").strip()
        label = _english_label(row.get("provider_entity_label"))
        if cid and label and cid not in labels:
            labels[cid] = label
    return labels


def beat_visibility_scopes(unit: dict[str, Any], plan: dict[str, Any]) -> list[list[dict[str, Any]]]:
    """Per beat, the entities whose visible range is *explicitly* partial.

    Sources (all already authored upstream; nothing is defaulted):
    ``ordered_prompt_specs[i].role_semantic_disambiguation.entity_visible_extent``,
    ``ordered_prompt_specs[i].cast[].visible_body_range|visible_extent|face_visibility``,
    ``plan.role_bindings[i].entity_face_visibility`` and
    ``provider_scope_projection.beats[i].entities[].visible_extent`` (index-aligned only).
    """
    beats = (plan.get("action_ir") or {}).get("causal_chains") or plan.get("beats") or []
    specs = unit.get("ordered_prompt_specs") or []
    roles = plan.get("role_bindings") or []
    scope_beats = (unit.get("provider_scope_projection") or {}).get("beats") or []
    if len(scope_beats) != len(beats):
        scope_beats = []
    labels = _entity_labels(unit, plan)
    speakers = _visible_speaker_ids(plan)
    result: list[list[dict[str, Any]]] = []
    for index in range(len(beats)):
        declared: list[tuple[str, str, str]] = []
        spec = specs[index] if index < len(specs) else {}
        role = spec.get("role_semantic_disambiguation") or {}
        for cid, value in (role.get("entity_visible_extent") or {}).items():
            declared.append((str(cid), str(value), "role_semantic_disambiguation.entity_visible_extent"))
        for cast in spec.get("cast") or []:
            cid = str(cast.get("character_id") or "").strip()
            for field in _VISIBILITY_FIELDS:
                if cid and cast.get(field):
                    declared.append((cid, str(cast[field]), f"cast.{field}"))
        role_binding = roles[index] if index < len(roles) else {}
        for cid, value in (role_binding.get("entity_face_visibility") or {}).items():
            declared.append((str(cid), str(value), "plan.role_bindings.entity_face_visibility"))
        if scope_beats:
            for row in scope_beats[index].get("entities") or []:
                if row.get("entity_id") and row.get("visible_extent"):
                    declared.append((str(row["entity_id"]), str(row["visible_extent"]),
                                     "provider_scope_projection.beats.entities.visible_extent"))
        rows: dict[str, dict[str, Any]] = {}
        two = final_framing_two(spec)
        for cid, value, source in declared:
            part = partial_visibility_part(value)
            if part is None or cid in rows:
                continue
            if two and (part == OTS_PART or part in _OTS_BACK_PARTS):
                continue  # DIRECTOR_TWO_SHOT_OTS_CLEANUP: a final TWO framing shows both faces, no OTS clause
            beat_speakers = speakers[index] if index < len(speakers) else set()
            if (part in _OTS_BACK_PARTS and beat_speakers and cid not in beat_speakers
                    and labels.get(cid, "") not in beat_speakers):
                part = OTS_PART  # a listener from behind while someone else speaks on screen (OTS_LISTENER_V1)
            rows[cid] = {
                "beat_index": index + 1,
                "entity_id": cid,
                "label": labels.get(cid, ""),
                "declared_value": value,
                "part": part,
                "source": source,
            }
        result.append(list(rows.values()))
    return result


def _visible_speaker_ids(plan: dict[str, Any]) -> list[set[str]]:
    """Per beat, the entity ids/labels that speak with visible lip-sync."""
    beats = (plan.get("action_ir") or {}).get("causal_chains") or plan.get("beats") or []
    rows = (plan.get("h3_crossmodal_speaker_binding") or {}).get("bindings") or []
    by_speaker = {str(row.get("speaker") or "").strip(): row for row in rows}
    result: list[set[str]] = []
    for beat in beats:
        speaker = str(beat.get("dialogue") or "").partition("：")[0].strip()
        row = by_speaker.get(speaker) if beat.get("dialogue") else None
        names: set[str] = set()
        if row and row.get("visible_speaker"):
            for key in ("character_id", "entity_id", "provider_entity_label"):
                if row.get(key):
                    names.add(str(row[key]))
        result.append(names)
    return result


def partial_clause(label: str, part: str) -> str:
    """The one canonical, entity-named partial-visibility clause."""
    if part == OTS_PART:
        return f"{label}: {ots_clause(label)}; do not reveal {label}'s face"
    if part == SOFT_PROFILE_PART:
        return f"{label}: {soft_profile_clause(label)}"
    if part:
        return (
            f"{label}: only {label}'s {part} in frame during this beat, "
            f"do not reveal {label}'s face or full body"
        )
    return f"{label}: do not reveal {label}'s face during this beat, {label}'s face stays out of frame"


def _beat_scope_clauses(
    uid: str, scopes: list[dict[str, Any]], speakers: set[str], beat_index: int,
) -> tuple[str, dict[str, str]]:
    clauses: list[str] = []
    evidence: dict[str, str] = {}
    for row in scopes:
        if row["entity_id"] in speakers or (row["label"] and row["label"] in speakers):
            raise ValueError(
                f"{uid}:H3_SHOT_SCOPE_CONFLICT:BEAT.{beat_index}:{row['entity_id']}:"
                "VISIBLE_LIP_SYNC_SPEAKER_DECLARED_PARTIAL"
            )
        if not row["label"]:
            raise ValueError(
                f"{uid}:H3_PARTIAL_VISIBILITY_ENGLISH_LABEL_MISSING:BEAT.{beat_index}:{row['entity_id']}"
            )
        clause = partial_clause(row["label"], row["part"])
        clauses.append(clause)
        evidence[f"BEAT.{beat_index}.VISIBILITY.{row['entity_id']}"] = clause
    if not clauses:
        return "", evidence
    return " Visibility for this beat only: " + "; ".join(clauses) + ".", evidence


def _camera_english(
    uid: str, shot_label: str, camera_plan: dict[str, Any], english: dict[str, Any], failures: list[str],
) -> dict[str, str]:
    """Resolve framing text in English; never invent and never leak CJK.

    A source field that exists only in Chinese (no ``<field>_en`` on the camera
    plan and no English-contract ``camera_plan``/``camera_plans`` entry) is not
    serialized; it is recorded in ``failures`` and surfaced in the receipt as
    ``untranslated_fields`` so the submit gate can decide, without breaking a
    line that has not yet authored English framing.
    """
    values: dict[str, str] = {}
    # CAMERA_GRAMMAR_V1 (lab E02): a source field the writer already authored in English is the
    # framing itself; the English-contract answer only translates CJK sources (E02's answers replaced
    # every writer framing with the placeholder "authored framing", so H3 never saw the framing).
    source_wins = camera_plan.get("camera_grammar") == "CAMERA_GRAMMAR_V1"
    for key in _CAMERA_TEXT_FIELDS:
        source = camera_plan.get(key)
        value = english.get(key) or camera_plan.get(f"{key}_en")
        if source_wins and source and str(source).strip() and not _CJK.search(str(source)):
            value = source
        if not value and source and not _CJK.search(str(source)):
            value = source
        value = str(value or "").strip().rstrip(".; ")
        if value and _CJK.search(value):
            value = ""
        if source and not value:
            failures.append(f"{uid}:H3_CAMERA_FIELD_ENGLISH_MISSING:{shot_label}:{key}")
        if value:
            values[key] = value
    return values


def _camera_scoped(camera_plan: dict[str, Any], english: dict[str, str], *, combat: bool = False) -> str:
    family = str(camera_plan.get("motion_family") or "STATIC").upper()
    direction = str(camera_plan.get("motion_direction") or "NONE").upper()
    scale = str(camera_plan.get("shot_scale") or "MEDIUM").upper()
    parts = [f"shot scale={scale}"]
    if camera_plan.get("camera_height"):
        parts.append(f"camera height={str(camera_plan['camera_height']).upper()}")
    if camera_plan.get("camera_side"):
        parts.append(f"camera side={str(camera_plan['camera_side']).upper()}")
    start, end = english.get("start_framing"), english.get("end_framing")
    if camera_plan.get("camera_grammar") == "CAMERA_GRAMMAR_V1":  # boilerplate framing says nothing
        start, end = (None if value and _BOILERPLATE_FRAMING.match(value) else value for value in (start, end))
    if family in {"STATIC", "LOCKED"}:
        if camera_plan.get("camera_grammar") == "CAMERA_GRAMMAR_V1":
            parts.append("locked camera; " + _FIXED_CAMERA_CLAUSE)
        else:
            parts.append("locked camera with no camera movement")
        if start:
            parts.append(f"hold the framing: {start}")
        if end and end != start:
            parts.append(f"end framing: {end}")
    else:
        parts.append(f"{_MOTION_MAPPING.get(family, family)}; direction={direction}")
        if _locked_dialogue_plan(camera_plan):
            parts.append(SINGLE_DIRECTION_CLAUSE_COMBAT if combat else SINGLE_DIRECTION_CLAUSE)
        if english.get("follow_subject"):
            parts.append(f"the camera follows {english['follow_subject']}")
        if english.get("subject_to_keep"):
            parts.append(f"keep {english['subject_to_keep']} in frame throughout the move")
        if start:
            parts.append(f"start framing: {start}")
        if end:
            parts.append(f"the move lands on the end framing: {end}" if combat
                         else f"the move lands on and holds the end framing: {end}")
    return "; ".join(parts) + _optical(camera_plan) + _camera_grammar_clause(camera_plan)


def _shot_rows(unit: dict[str, Any], plan: dict[str, Any], action_beats: list[dict[str, Any]]) -> list[dict[str, Any]]:
    uid = str(plan["unit_id"])
    roles = plan.get("role_bindings") or []
    specs = unit.get("ordered_prompt_specs") or []

    def shot_id(index: int) -> str:
        role = roles[index] if index < len(roles) else {}
        spec = specs[index] if index < len(specs) else {}
        return str(role.get("shot_id") or spec.get("shot_id") or "").strip()

    plan_rows = plan.get("per_shot_camera_plans") or []
    unit_rows = unit.get("per_shot_camera_plans") or []
    if plan_rows:
        if len(plan_rows) == len(action_beats):
            return [{"shot_id": str(row.get("shot_id") or shot_id(i)), "start": beat["start_seconds"],
                     "end": beat["end_seconds"], "camera_plan": row.get("camera_plan") or {}}
                    for i, (row, beat) in enumerate(zip(plan_rows, action_beats))]
        return [{"shot_id": str(row.get("shot_id") or ""), "start": row["start_seconds"],
                 "end": row["end_seconds"], "camera_plan": row.get("camera_plan") or {}} for row in plan_rows]
    if unit_rows:
        if len(unit_rows) != len(action_beats):
            raise ValueError(f"{uid}:H3_PER_SHOT_CAMERA_COUNT_MISMATCH:{len(unit_rows)}!={len(action_beats)}")
        return [{"shot_id": str(row.get("shot_id") or shot_id(i)), "start": beat["start_seconds"],
                 "end": beat["end_seconds"],
                 "camera_plan": row.get("camera_plan") if isinstance(row.get("camera_plan"), dict) else row}
                for i, (row, beat) in enumerate(zip(unit_rows, action_beats))]
    return []


def _shot_boundary(unit: dict[str, Any], index: int, previous: dict[str, Any], current: dict[str, Any], uid: str) -> str:
    contracts = unit.get("internal_transition_contracts") or []
    mode = str((contracts[index] or {}).get("transition_mode") or "").upper() if index < len(contracts) else ""
    if mode in _CUT_TRANSITION_MODES or (not mode and previous["shot_id"] and current["shot_id"]
                                         and previous["shot_id"] != current["shot_id"]):
        return "hard cut to a new framing"
    if mode in _CONTINUOUS_TRANSITION_MODES or (not mode and previous["shot_id"]
                                                and previous["shot_id"] == current["shot_id"]):
        return "no cut; one continuous camera move into this framing"
    raise ValueError(f"{uid}:H3_SHOT_BOUNDARY_UNDECLARED:{index + 1}->{index + 2}")


def _camera_section(
    unit: dict[str, Any], plan: dict[str, Any], contract: dict[str, Any], action_beats: list[dict[str, Any]], *,
    combat: bool = False,
) -> tuple[str, list[dict[str, Any]]]:
    uid = str(plan["unit_id"])
    rows = _shot_rows(unit, plan, action_beats)
    if not rows:
        camera_plan = plan.get("camera_plan") or {}
        failures: list[str] = []
        english = _camera_english(uid, "UNIT", camera_plan, contract.get("camera_plan") or {}, failures)
        one_take = _ONE_TAKE_CLAUSE if camera_plan.get("camera_grammar") == "CAMERA_GRAMMAR_V1" else ""
        return _camera_scoped(camera_plan, english, combat=combat) + one_take + _strict_lock_clause(
            unit, plan, [camera_plan], bool(one_take)), [{
            "shot_id": "UNIT", "fields": sorted(english), "untranslated_fields": failures,
        }]
    translated = contract.get("camera_plans") or contract.get("per_shot_camera_plans") or []
    lines = ["per-shot camera; each line applies only to its own time window"]
    receipt = []
    for index, row in enumerate(rows):
        english_source = translated[index] if index < len(translated) and isinstance(translated[index], dict) else {}
        label = row["shot_id"] or f"SHOT_{index + 1}"
        missing: list[str] = []
        english = _camera_english(uid, label, row["camera_plan"], english_source, missing)
        boundary = "opening shot" if index == 0 else _shot_boundary(unit, index - 1, rows[index - 1], row, uid)
        lines.append(
            f"SHOT {index + 1} [{float(row['start']):g}s-{float(row['end']):g}s] ({boundary}): "
            + _camera_scoped(row["camera_plan"], english, combat=combat)
        )
        receipt.append({
            "shot_id": label, "boundary": boundary, "fields": sorted(english), "untranslated_fields": missing,
        })
    if one_take_applies([row["camera_plan"] for row in rows], [row["boundary"] for row in receipt]):
        lines[0] += _ONE_TAKE_CLAUSE + _strict_lock_clause(unit, plan, [row["camera_plan"] for row in rows], True)
    return "\n".join(lines), receipt


def _strict_lock_clause(unit: dict[str, Any], plan: dict[str, Any], camera_plans: list[dict[str, Any]],
                        one_take: bool) -> str:
    """CAMERA_GRAMMAR_V1 default strict camera lock (owner 2026-10-26, lab E06): every single-take locked-camera
    unit's camera line also freezes the frame size; h3_camera_lock "standard" opts out; else ""."""
    locked = one_take and bool(camera_plans) and all(
        str((p or {}).get("motion_family") or "STATIC").upper() in {"STATIC", "LOCKED"} for p in camera_plans)
    stamped = director_active(unit, plan)
    applies = strict_camera_lock_applies(unit, stamped=stamped, locked_single_take=locked)
    clause = "; " + CAMERA_LOCK_FROZEN_CLAUSE if applies and locked else ""
    if stamped and locked:  # engine redo after an objective Q2 push-in FAIL (q2_auto_redo, owner 2026-10-29)
        clause += "".join("; " + v[0].lower() + v[1:].rstrip(".") for v in redo_finding_sentences(unit))
    return clause


_ONE_TAKE_CLAUSE = "; " + ONE_TAKE[0].lower() + ONE_TAKE[1:].rstrip(".")
_FIXED_CAMERA_CLAUSE = FIXED_CAMERA_POSITION[0].lower() + FIXED_CAMERA_POSITION[1:].rstrip(".")
#: English constraint sentence -> the provider expert's Chinese wording (h3_constraint_language "zh"), longest first
_ZH_CONSTRAINTS = (
    (ONE_TAKE + " " + FIXED_CAMERA_POSITION,
     H3_CONSTRAINT_ZH["one_take"] + "；" + H3_CONSTRAINT_ZH["fixed_camera"] + "。"),
    (NO_DUPLICATE_PEOPLE, H3_CONSTRAINT_ZH["no_duplicate"]),
    (ONLY_THESE_LINES, H3_CONSTRAINT_ZH["only_these_lines"]),
    (ONLY_THIS_LINE, H3_CONSTRAINT_ZH["only_this_line"]),
    (NO_VOICE_SILENT, H3_CONSTRAINT_ZH["silent"]),
    (ONE_TAKE, H3_CONSTRAINT_ZH["one_take"] + "。"),
    (FIXED_CAMERA_POSITION, H3_CONSTRAINT_ZH["fixed_camera"] + "。"),
    (_ONE_TAKE_CLAUSE, "; " + H3_CONSTRAINT_ZH["one_take"]),
    (_FIXED_CAMERA_CLAUSE, H3_CONSTRAINT_ZH["fixed_camera"]),
)


def localize_constraints(text: str, language: str) -> str:
    """Swap only the provider-expert constraint sentences into Chinese ("zh"); "en" returns text unchanged."""
    if language != "zh" or not text:
        return text
    for english, chinese in _ZH_CONSTRAINTS:
        text = text.replace(english, chinese)
    return text


def one_take_applies(camera_plans: list[dict[str, Any]], boundaries: list[str]) -> bool:
    """CAMERA_GRAMMAR_V1 units whose shots join without a hard cut are one continuous take."""
    return (any(isinstance(row, dict) and row.get("camera_grammar") == "CAMERA_GRAMMAR_V1" for row in camera_plans)
            and not any("cut" in str(b) and not str(b).startswith("no cut") for b in boundaries))


# ---------------------------------------------------------------------------
# Final-text checkers, importable by the submit boundary gate.
# ---------------------------------------------------------------------------

_BEAT_LINE = re.compile(r"^\[(\d+(?:\.\d+)?)s-(\d+(?:\.\d+)?)s\] Start from ")
_FACE_FORBID = re.compile(
    r"(cropped body parts|\bits face\b|do not (?:widen the frame to )?reveal\b[^.;]*\b(?:face|full body)"
    r"|face out of frame|(?:face|mouth)[^.;]{0,40}\b(?:outside|out of) (?:the )?frame)",
    re.IGNORECASE,
)
_NAMED_FORBID = re.compile(r"do not reveal (.+?)'s face")


def partial_clause_leaks(text: str, plan: dict[str, Any], unit: dict[str, Any] | None = None) -> list[str]:
    """Return every partial-visibility clause that escapes its declared scope.

    A face/full-body prohibition is legal only inside a timed beat line, only
    when it names an entity whose visible range is explicitly partial in that
    beat, and never for that beat's visible lip-sync speaker.  Generic wording
    ("its face", "cropped body parts") and prohibitions outside beat lines are
    always leaks.  A declared partial entity with no clause is reported as
    ``PARTIAL_CLAUSE_MISSING``.  Empty list == clean.
    """
    unit = unit or {}
    scopes = beat_visibility_scopes(unit, plan)
    speakers = _visible_speaker_ids(plan)
    labels = _entity_labels(unit, plan)
    speaker_labels = [
        {labels.get(value, value) for value in names} | names for names in speakers
    ]
    findings: list[str] = []
    beat_number = 0
    for line in text.splitlines():
        is_beat = bool(_BEAT_LINE.match(line))
        if is_beat:
            beat_number += 1
        expected = scopes[beat_number - 1] if is_beat and beat_number <= len(scopes) else []
        expected_labels = {row["label"] for row in expected if row["label"]}
        found_labels: set[str] = set()
        for fragment in re.split(r"(?<=[.;])\s+", line):
            if not _FACE_FORBID.search(fragment):
                continue
            if not is_beat:
                findings.append(f"PARTIAL_CLAUSE_OUTSIDE_BEAT_SCOPE:{fragment.strip()[:80]}")
                continue
            named = _NAMED_FORBID.search(fragment)
            if not named:
                findings.append(f"PARTIAL_CLAUSE_GENERIC_UNNAMED:BEAT.{beat_number}:{fragment.strip()[:80]}")
                continue
            label = named.group(1).strip()
            found_labels.add(label)
            if label not in expected_labels:
                findings.append(f"PARTIAL_CLAUSE_LEAK:BEAT.{beat_number}:{label}")
            if beat_number <= len(speaker_labels) and label in speaker_labels[beat_number - 1]:
                findings.append(f"PARTIAL_CLAUSE_VISIBLE_SPEAKER_CONFLICT:BEAT.{beat_number}:{label}")
        if is_beat:
            for label in sorted(expected_labels - found_labels):
                findings.append(f"PARTIAL_CLAUSE_MISSING:BEAT.{beat_number}:{label}")
    return list(dict.fromkeys(findings))


_MOVE_WORDS = re.compile(
    r"(execute the declared move|\bmove lands\b|\b(?:dolly|pan|truck|track|tilt|crane|arc|follow|push|pull)\b)",
    re.IGNORECASE,
)


def locked_camera_move_conflicts(text: str) -> list[str]:
    """Return camera entries that declare a locked camera and a move together."""
    match = re.search(r"^camera: (.*?)(?=^physical_continuity:)", text, re.MULTILINE | re.DOTALL)
    if not match:
        return []
    findings = []
    for index, entry in enumerate(re.split(r"\n(?=SHOT \d+ )", match.group(1)), 1):
        instructions = re.sub(r"(?:hold the framing|start framing|end framing|fixed camera position): [^;]*", "", entry,
                              flags=re.IGNORECASE)
        if "locked camera" in instructions and _MOVE_WORDS.search(instructions):
            findings.append(f"LOCKED_CAMERA_WITH_MOVE_INSTRUCTION:{index}:{entry.strip()[:80]}")
    return findings


DIALOGUE_LANGUAGE_TAGS = {"zh": "Chinese", "en": "English", "ja": "Japanese", "ko": "Korean",
                          "es": "Spanish"}  # = lang_profile h3_tag


def _dialogue_partition(raw: str, language: str = "zh") -> tuple[str, str, str]:
    """``speaker：words``; English / Japanese / Korean dialogue may also use an ASCII colon.

    A long line split into same-speaker continuation lines (build_nalu_preproduction repeats the prefix on each
    fragment) is one utterance: the continuation labels are metadata, never spoken words, and the fragments are
    joined (no separator in Chinese, a space in English).  Field device …1324 E04-VU-010 rendered
    ``<d>[Chinese] …灵石，\n金公子：我搜集了…</d>`` and H3 would have read the label aloud."""
    speaker, separator, words = raw.partition("：")
    if not separator and language in ("en", "ja", "ko", "es"):
        speaker, separator, words = raw.partition(":")
    if separator and "\n" in words:
        label = speaker.strip()
        fragments = []
        for line in words.splitlines():
            line = line.strip()
            for sep in ("：", ":"):
                if label and line.startswith(label + sep):
                    line = line[len(label) + len(sep):].strip()
                    break
            if line:
                fragments.append(line)
        # Korean and Spanish are spaced like English
        words = (" " if language in ("en", "ko", "es") else "").join(fragments)
    return speaker, separator, words


#: Writer emotion word -> English adjective for director units without performance.delivery_en
#: (multi-character keys first so 平静 is not read as 静).  Unmapped emotions keep the canned clause.
_EMOTION_EN = (
    ("平静", "calm"), ("紧张", "tense"), ("厌", "contemptuous"), ("怒", "angry"), ("冷", "cold"),
    ("惧", "frightened"), ("怕", "frightened"), ("悲", "grieving"), ("哀", "grieving"), ("喜", "delighted"),
    ("疑", "suspicious"), ("急", "urgent"), ("讥", "mocking"), ("嘲", "mocking"), ("惊", "startled"),
    ("羞", "embarrassed"), ("疲", "weary"),
)


#: words of a line that may also stand in a description of the voice
_LINE_STOPWORDS = frozenset("a an and are as at be but by did do does for from had has have he her him his i in is it "
                            "its me my not of on or our she so that the their them then they this to us was we were "
                            "what when where who why will with you your".split())
_LINE_FRAGMENT = re.compile(r"^(?:(?:and|then|but)\s+)*(?:say|says|begin|begins|start|starts|on|through|into|under|before|"
                            r"after|with|let|lift|finish|drop|release|put|stress|land|soften|slow|leave|hold|keep|"
                            r"lose|raise|lower|push|pull|make|give|take|end|fade|fall|break)\b.*$", re.IGNORECASE)
#: one-word emotions of hand-written contracts that _EMOTION_EN does not map
_MANNER_EMOTION_EN = (("怯", "timid"), ("怜", "tender"), ("戏", "playful"), ("坚", "resolute"))
#: H3's shortest clip is 4 s and a short line takes about one: it filled the rest with more speech
AFTER_THE_LINE = ("After this line {who} is silent until the end of the clip, lips closed, only breathing and looking; "
                  "the rest of the clip has room sound only.")
VOICE_MANNER_HEAD = "tone of voice only, never words to be spoken"


def voice_manner(direction: str, line: str) -> str:
    """VOICE_MANNER_ONLY_V1 (ROAN order E01, device 0430, 2026-12-16): the delivery note without every clause that
    quotes the line or tells the actor what to do.  「lift Miri slightly and leave sit hanging as a real question」 stood right behind
    <d>Where does Miri sit?</d> and H3 went on to say "and then leave sit hanging"; six of seven dialogue clips kept
    talking after their line, several in the words of their own note.  "" when nothing but such clauses is left."""
    spoken = {w for w in re.findall(r"[a-z']+", line.lower()) if w not in _LINE_STOPWORDS}
    spoken |= {w.split("'")[0] for w in spoken if "'" in w}
    kept = []
    for clause in re.split(r"[,.;:]\s*|\s+(?:and|then|but)\s+", direction):
        words = re.findall(r"[a-z']+", clause.lower())
        if not words or any(w in spoken or w.split("'")[0] in spoken for w in words) or _LINE_FRAGMENT.match(clause):
            continue
        kept.append(re.sub(r"^(?:and|then|but)\s+", "", clause.strip(), flags=re.IGNORECASE))
    return ", ".join(dict.fromkeys(kept))


def _performance_direction(performance: Any) -> str:
    """CAMERA_GRAMMAR_V1 dialogue delivery from the writer's performance column ("" = keep the canned clause)."""
    if not isinstance(performance, dict):
        return ""
    direction = _plain_en(re.sub(r"[<>\[\]]", "", str(performance.get("delivery_en") or "")), 200)
    if not direction:
        emotion = str(performance.get("emotion") or "")
        found: list[tuple[int, str]] = []
        for key, word in _EMOTION_EN:
            at = emotion.find(key)
            if at >= 0 and word not in [w for _, w in found]:
                found.append((at, word))
                emotion = emotion.replace(key, " " * len(key))
        direction = ", ".join(word for _, word in sorted(found))
    if not direction:
        return ""
    return (f"Performance: {direction}. Natural human speech with real breaths and pauses; expressive intonation "
            "with clear rises and falls in pitch and volume, the key words stressed; never a flat read-aloud tone.")


def speaker_listener(unit: dict[str, Any], speaker_id: str) -> dict[str, str]:
    """{listener_id, listener (English label or ""), declared_side} of the spec where ``speaker_id`` speaks."""
    for spec in unit.get("ordered_prompt_specs") or []:
        if not isinstance(spec, dict):
            continue
        role = spec.get("role_semantic_disambiguation") or {}
        if str(role.get("dialogue_speaker_id") or role.get("lip_owner_id") or "") != speaker_id:
            continue
        listener_id = str(role.get("dialogue_listener_id") or "").strip()
        row = next((r for r in unit.get("character_entities") or []
                    if isinstance(r, dict) and listener_id
                    and str(r.get("character_id") or r.get("entity_id") or "") == listener_id), {})
        label = next((_english_label(v) for v in (row.get("name_en"), row.get("english_name"),
                                                  row.get("canonical_name"), role.get("dialogue_listener"))
                      if _english_label(v)), "")
        return {"listener_id": listener_id, "listener": label,
                "declared_side": _cgp.declared_listener_side(role, spec)}
    return {"listener_id": "", "listener": "", "declared_side": ""}


def speaker_gaze_clause(unit: dict[str, Any], binding: dict[str, Any] | None) -> str:
    """CAMERA_GRAMMAR_V1 speaking units: H3 pans to reveal whatever the speaker looks at (lab Holmes E03), and
    "eyes on the listener" alone let the speaker stare into the lens (E05, line owner 2026-10-26).  The speaker
    looks just off the lens toward the listener's side (declared side, else the pair order so a shot and its
    reverse face each other); the camera never follows the gaze.  "" for an offscreen speaker."""
    if not binding or not binding.get("visible_speaker"):
        return ""
    cid = str(binding.get("character_id") or "")
    label = str(binding.get("provider_entity_label") or "").strip() or "The speaker"
    found = speaker_listener(unit, cid)
    cast = [r.get("character_id") or r.get("entity_id") for r in unit.get("character_entities") or []
            if isinstance(r, dict)]
    side = _cgp.speaker_gaze_side(cid, found["listener_id"], declared=found["declared_side"], cast_ids=cast)
    sentence = _cgp.speaker_gaze_sentence(label, side["side"], found["listener"])
    if found["listener_id"] and _frame_aspect().unit_aspect(unit) == "16:9":
        # LANDSCAPE_16x9_CRAFT_V1 §2: the wide frame states each side of the axis (portrait text unchanged)
        sentence += " " + _cgp.landscape_position_sentence(label, side["side"], found["listener"])
    return sentence


#: reference role of a scene's location image (lines/nalu/runtime/tools/scene_location_lock.LOCATION_REFERENCE_ROLE)
SCENE_LOCATION_REFERENCE_ROLE = "SCENE_LOCATION_REFERENCE"


def _bili_v1_beat_lines(unit: dict[str, Any], plan: dict[str, Any], source: dict[str, Any],
                        spec_action: dict[str, Any], dialogue_binding: dict[str, Any] | None, line: str,
                        evidence: dict[str, str], beat_number: int) -> str:
    """BILI_V1 only (CHANGE_SPEC WP4 item 2): the V1 beat line with the authored ``lead_in_reaction_en`` first and the
    authored ``listener_reaction_en`` of the visible listeners after it (V2 states both the same way)."""
    try:
        position = int(source.get("source_index")) - 1
    except (TypeError, ValueError):
        position = -1
    specs = unit.get("ordered_prompt_specs") or []
    spec = specs[position] if 0 <= position < len(specs) and isinstance(specs[position], dict) else {}
    labels = _entity_labels(unit, plan)
    visible = []
    for member in spec.get("cast") or []:
        if not isinstance(member, dict) or str(member.get("face_visibility") or "") == "OFFSCREEN_VOICE_ONLY":
            continue
        cid = str(member.get("character_id") or "")
        label = labels.get(cid) or _plain_en(member.get("character"), 80)
        if label and (cid, label) not in visible:
            visible.append((cid, label))
    role = spec.get("role_semantic_disambiguation") or {}
    if dialogue_binding is not None:
        owner_id = str(dialogue_binding.get("character_id") or role.get("dialogue_speaker_id") or "")
        owner_label = str(dialogue_binding.get("provider_entity_label") or labels.get(owner_id, ""))
    else:
        owner_id = str(role.get("primary_actor_id") or spec_action.get("subject_id") or "")
        owner_label = labels.get(owner_id, "")
    owner = [(owner_id, owner_label)] if owner_label else []
    owners = owner + [row for row in visible if row[1] != owner_label]
    lead = _bili.lead_in_sentences(spec_action, owners)
    if lead:
        evidence[f"BEAT.{beat_number}.LEAD_IN_REACTION"] = " ".join(lead)
        stamp = re.match(r"^\[[^\]]*\]\s*", line)  # after the beat's "[0s-3s] " time stamp
        cut = stamp.end() if stamp else 0
        line = line[:cut] + " ".join(lead) + " " + line[cut:]
    if dialogue_binding is not None:
        listeners = [row for row in visible if row[1] != owner_label and row[0] != owner_id]
        reaction = _bili.listener_reaction_sentences(spec_action, listeners)
        if reaction:
            evidence[f"BEAT.{beat_number}.LISTENER_REACTION"] = " ".join(reaction)
            line += " " + " ".join(reaction)
        # E27 2026-11-25: the compiled micro-performance (entry -> change on the stressed word -> end frame)
        try:
            window = (float(source["start_seconds"]), float(source["end_seconds"]))
        except (KeyError, TypeError, ValueError):
            window = None
        listener = labels.get(str(role.get("dialogue_listener_id") or ""), "")
        authored = _bili.authored_performance_lines(spec_action, owner_label, listener)  # E28: writer's acting
        timeline = (" ".join([authored[0].rstrip(":") + "."] + [r[2:] for r in authored[1:]]) if authored else
                    _bili.performance_timeline_line(spec_action, owner_label, listener, window))
        if timeline:
            evidence[f"BEAT.{beat_number}.PERFORMANCE_TIMELINE"] = timeline
            line += " " + timeline
    # E27 脑补: what the viewer must see (stakes, the shot's detail, each one's business, the environment once)
    skip = {"ENVIRONMENT"} if evidence.get("VISUAL.ENVIRONMENT") else set()
    for key, sentence in _bili.visual_sentences(spec, visible, speaking=dialogue_binding is not None, skip=skip):
        evidence[f"BEAT.{beat_number}.VISUAL.{key}"] = sentence
        if key == "ENVIRONMENT":
            evidence["VISUAL.ENVIRONMENT"] = sentence
        line += " " + sentence
    return line


def _spec_action(specs: list[Any], source_index: Any) -> dict[str, Any]:
    """``ordered_prompt_specs[source_index - 1].action`` on every path (V1 / V2, any camera grammar), {} if absent."""
    try:
        position = int(source_index) - 1
    except (TypeError, ValueError):
        return {}
    spec = specs[position] if 0 <= position < len(specs) else None
    action = (spec.get("action") if isinstance(spec, dict) else None) or {}
    return action if isinstance(action, dict) else {}


def _spec_performance(specs: list[Any], source_index: Any) -> Any:
    """``ordered_prompt_specs[source_index - 1].action.performance`` (beats are 1-based over the specs)."""
    try:
        position = int(source_index) - 1
    except (TypeError, ValueError):
        return None
    spec = specs[position] if 0 <= position < len(specs) else None
    return ((spec.get("action") or {}) if isinstance(spec, dict) else {}).get("performance")


#: COMBAT_UNIT_DIRECTION_V1 (Roger 2026-11-06, E15 打斗像静态 PPT): a combat beat's condensed feedback must
#: not tell the model to settle — the exchange keeps moving through the contact into the new position.
COMBAT_CONDENSED_FEEDBACK = (
    "the initiated action stated above lands in real time and carries straight through to the end state stated "
    "above; contact first, then both bodies keep moving with the force, no pause, no pose"
)


def _combat_beat(source: dict[str, Any]) -> bool:
    return str(source.get("action_kind") or "").strip().upper() == "COMBAT" or bool(source.get("force_origin"))


def _ladder_beat(source: dict[str, Any]) -> bool:
    """A beat whose move is authored as a COMBAT ladder.

    NOT ``_combat_beat``: every beat carries a ``force_origin``, so that predicate is true for dialogue
    and approach beats too (E15 VU-003/VU-030 2026-11-08 got shot lists and blew the rune limit).  The
    ladder belongs to beats the script actually fights in, or to a beat that carries authored shots.
    """
    if source.get("combat_shots"):
        return True
    kind = source.get("source_action_kind") or source.get("action_kind")
    return str(kind or "").strip().upper() == "COMBAT"


def _similar(a: object, b: object, *, minimum: float = 0.88) -> bool:
    """True when two clauses state the same thing (D-68 chains make neighbours near-identical)."""
    from difflib import SequenceMatcher

    left, right = _condense_ws(a).lower(), _condense_ws(b).lower()
    if not left or not right:
        return False
    if left == right:
        return True
    return SequenceMatcher(None, left, right).ratio() >= minimum


def _condense_ws(value: object) -> str:
    """Whitespace/punctuation-insensitive key, for "are these two clauses the same sentence?"."""
    return re.sub(r"[\s，,。.;；:：!！?？]+", "", str(value or ""))


def _condense_feedback(value: Any, translated: dict[str, Any], *, combat: bool = False) -> str:
    """Collapse a feedback string that verbatim restates this beat's own action and exit state.

    The provider already renders the action and the end state earlier in the same
    beat line; restating both in the feedback clause doubles that text inside a
    10,000-rune budget.  Only an exact restatement is collapsed, so a feedback
    clause that adds a new fact is always passed through unchanged.
    """
    text = str(value or "").strip()
    if not text:
        return text
    action = str(translated.get("primary_action") or "").strip()
    exit_state = str(translated.get("exit_state") or "").strip()
    if len(action) < 40 or len(exit_state) < 20:
        return text
    if action[:40] not in text or exit_state[:20] not in text:
        return text
    if combat:
        return COMBAT_CONDENSED_FEEDBACK
    return (
        "the initiated action stated above plays through and settles at the end state stated above; "
        "contact first, then gaze and jaw, shoulders, neck and weight settle last"
    )


def _condense_sound_quotes(rows: list[str], beats: list[dict[str, Any]]) -> list[str]:
    """Point a sound row at the beat action instead of restating it verbatim.

    A beat's own ``primary_action`` is sentence-initial-capitalised ("The
    petals ...") but every sound row quotes it mid-sentence after an opening
    clause ("... contact sound for \"the petals ...\""), so a case-sensitive
    ``action in text`` silently fails to match whenever the action's first word
    is not a proper noun, leaving that one row unCondensed while its sibling
    rows (whose actions happen to open with a name) collapse normally
    (E12-VU-003, over the 10,000-rune provider limit with this row alone
    carrying ~200 duplicate runes).  Matching on a lower-cased first letter,
    with the remainder of the sentence still compared verbatim, closes that
    gap without weakening the match.
    """
    actions = [str(beat.get("primary_action") or "").strip() for beat in beats]
    # A COMBAT beat's English action is split into shot moves before it ever reaches the sound rows, so the
    # quoted text in a foley row is the *shots* joined, not primary_action (E15 VU-020 paid ~450 runes for
    # this) — collect those too, longest first, so the widest match wins.
    for beat in beats:
        for shot in beat.get("combat_shots") or []:
            move = str((shot or {}).get("move") or "").strip()
            if len(move) >= 40:
                actions.append(move)
    actions = [action for action in actions if len(action) >= 40]
    actions.sort(key=len, reverse=True)
    if not actions:
        return rows
    condensed: list[str] = []
    for row in rows:
        text = row
        for action in sorted(actions, key=len, reverse=True):
            if action in text:
                text = text.replace(action, "the action stated for that shot")
            elif action[:1].lower() + action[1:] in text:
                text = text.replace(action[:1].lower() + action[1:], "the action stated for that shot")
        condensed.append(text)
    return condensed


def _merge_shot_scoped_rows(rows: list[str]) -> list[str]:
    """Keep one row per shot, but state the shared instruction once.

    A combat unit's foley is authored per shot ("Shot E15-S12-01 only: close-range real contact sound, from
    the cloth, footsteps and the firewood knife …"): three shots of the same unit produced three rows that
    differ only in the shot id, ~510 runes of E15 VU-020's 10 000 budget.  Each row keeps its own scope and
    its own place in the receipt (the coverage gate checks SOUND.FOLEY.N row by row), while the repeated body
    is written once and referred to afterwards.
    """
    if len(rows) < 2:
        return rows
    import re as _re

    # only rows that all carry their own "Shot <id> only:" scope can be merged; otherwise the merged row would
    # lose the scope it refers to and read as a dangling "same sound"
    if not all(_re.search(r"Shot [A-Z0-9-]+ only:", row) for row in rows):
        return rows
    stripped = [_re.sub(r"\s*Shot [A-Z0-9-]+ only:\s*", "", row).strip() for row in rows]
    if not all(_similar(stripped[0], row, minimum=0.80) for row in stripped[1:]):
        return rows
    merged = [rows[0]]
    for row in rows[1:]:
        shot = _re.search(r"Shot ([A-Z0-9-]+) only:", row)
        merged.append(f"{'Shot ' + shot.group(1) + ' only: ' if shot else ''}same sound")
    return merged


def _collapse_shared_unit_policy(rows: list[str]) -> list[str]:
    """Keep a byte-identical unit-wide trailing clause once instead of once per shot."""
    if len(rows) < 2:
        return rows
    tail = rows[0]
    for row in rows[1:]:
        n = 0
        while n < min(len(tail), len(row)) and tail[-1 - n] == row[-1 - n]:
            n += 1
        tail = tail[len(tail) - n:]
    # The common suffix is found character by character, so it can start mid-word ("…into the tree trun" +
    # "k; SELECTIVE…", E15 VU-017 2026-11-09).  Snap it forward to the next word boundary so no row is left
    # ending in half a word.
    def _mid_word(row: str, suffix: str) -> bool:
        head = row[: len(row) - len(suffix)]
        return bool(head) and bool(suffix) and head[-1].isalnum() and suffix[0].isalnum()
    while tail and any(_mid_word(row, tail) for row in rows):
        cut = tail.find(" ")
        tail = tail[cut + 1:] if cut >= 0 else ""
    if len(tail) < 60:
        return rows
    collapsed = [rows[0]]
    for row in rows[1:]:
        trimmed = row[: len(row) - len(tail)].rstrip(" ;,，；")
        collapsed.append(trimmed + " (unit-wide music policy as above)" if trimmed else rows[0])
    return collapsed


def _beat(
    source: dict[str, Any], translated: dict[str, Any], *, dialogue_binding: dict[str, Any] | None,
    positive_single_subject: bool = False, language: str = "zh", performance: Any = None,
    shared_clauses: set[str] | None = None, locked_dialogue_policy: bool = False,
    unit_has_dialogue: bool = False, speaker_label: str | None = None,
    ladder_first: bool = True,
) -> tuple[str, dict[str, str]]:
    index = int(source["source_index"])
    prefix = f"BEAT.{index}"
    entry_state = translated["entry_state"]
    force_origin = translated.get("force_origin") or entry_state
    # A beat whose force simply continues the inherited entry pose has an
    # identical force_origin/entry_state pair; "Start from X. Force origin: X."
    # then restates the same sentence twice in a row for no new fact (K-series
    # 10,000-rune budget, E12-VU-003).  The coverage gate only requires the
    # FORCE_ORIGIN fact's text to appear somewhere in the prompt
    # (provider_semantic_coverage._normal(evidence) in normalized_prompt), and
    # "Start from X." already satisfies that when the two are equal, so the
    # second clause is dropped only in that exact case; a genuinely distinct
    # force_origin is always rendered in full.
    force_origin_clause = "" if force_origin == entry_state else f" Force origin: {force_origin}."
    line = (
        f"[{source['start_seconds']:g}s-{source['end_seconds']:g}s] "
        f"Start from {entry_state}.{force_origin_clause} "
        f"{translated['primary_action']}"
    )
    interaction_mode = str(source.get("interaction_mode") or "NONE")
    interaction_label = {
        "CONTACT": "physical contact",
        "EVASION": "clear evasion",
        "THREAT_THRESHOLD": "pre-contact threat threshold",
    }.get(interaction_mode, "no person-to-person interaction")
    evidence = {
        f"{prefix}.ENTRY": entry_state,
        f"{prefix}.ACTION": translated["primary_action"],
        f"{prefix}.FORCE_ORIGIN": force_origin,
        f"{prefix}.INTERACTION_MODE": interaction_label,
        f"{prefix}.EXIT": translated["exit_state"],
    }
    # A beat whose contact_point says there is no contact (本拍无接触 / "No contact in this beat") is a
    # setup or approach beat: never label it "physical contact" (E15 VU-020 2026-11-07, Roger).
    no_contact_beat = (str(source.get("contact_point") or "").strip().startswith(("本拍无接触", "无接触"))
                       or str(translated.get("contact_point") or "").strip().lower().startswith("no contact"))
    if no_contact_beat and interaction_mode == "CONTACT":
        interaction_label = "no contact in this beat"
        evidence[f"{prefix}.INTERACTION_MODE"] = interaction_label
    if source.get("contact_time_seconds") is not None and not no_contact_beat:
        contact_time = f"{float(source['contact_time_seconds']):g}s"
        line += f" Interaction mode: {interaction_label}; the interaction point is reached at {contact_time}"
        evidence[f"{prefix}.CONTACT_TIME"] = contact_time
    elif interaction_mode != "NONE":
        # No contact timestamp, but the interaction mode is still required by the coverage gate.
        # Emit the label unconditionally so coverage can find it in the rendered text.
        line += f" Interaction mode: {interaction_label}"
    if source.get("contact_point"):
        line += f" at {translated['contact_point']}"
        evidence[f"{prefix}.CONTACT_POINT"] = translated["contact_point"]
    if source.get("primary_feedback"):
        primary_feedback = translated.get("primary_feedback") or translated.get("force_feedback")
        primary_feedback = _condense_feedback(primary_feedback, translated, combat=_combat_beat(source))
        evidence[f"{prefix}.PRIMARY_FEEDBACK"] = primary_feedback
        if shared_clauses is not None and primary_feedback in shared_clauses:
            # identical to an earlier beat's feedback, already written out in this prompt: say nothing rather
            # than point at "the first beat's result", which is a different result (E15 VU-002 blind review)
            pass
        else:
            if shared_clauses is not None:
                shared_clauses.add(primary_feedback)
            line += f"; primary feedback: {primary_feedback}"
    translated_secondary = translated.get("secondary_feedback") or []
    for secondary_index, value in enumerate(translated_secondary, 1):
        line += f"; secondary feedback: {value}"
        evidence[f"{prefix}.SECONDARY_FEEDBACK.{secondary_index}"] = value
    # COMBAT_MOTION_V1 (Roger 2026-11-08 seq=219): a fight beat that carries an authored action ladder
    # is rendered as [Shot N] lines, not as the state template.  Inactive policy / no ladder keeps the
    # legacy line byte-for-byte, so delivered episodes recompile identically.
    ladder_text, ladder_facts = _combat_shot_lines(source, translated) if _ladder_beat(source) else (None, {})
    if ladder_text:
        # The shot list carries the action; the facts the coverage gate looks for (interaction mode, contact
        # time, contact point, feedback, exit) are stated once around it so nothing is dropped, and the
        # sentences a fight must not be written as (Start from / Force origin / End at) are gone.
        #
        # force_origin is NOT restated: for a fight beat it is the authored arrow-chain of the very moves the
        # ladder lists ("手握长柄劈下→刃落矛杆一下→滚杆推开一臂"), so writing it above the list said the same
        # move three times and cost E15 VU-020 ~900 runes.  The ladder's first shot IS the force origin; the
        # evidence points at it.
        if shared_clauses is not None and entry_state in shared_clauses:
            # D-68 chains every beat onto the previous one's exit; that exit is the line above.
            head_state = "the state this beat inherits from the line above"
        else:
            head_state = entry_state
        head = (f"[{source['start_seconds']:g}s-{source['end_seconds']:g}s] "
                f"From {head_state}; the move runs without stopping.")
        facts: list[str] = []
        if interaction_mode != "NONE":
            facts.append(f"Interaction mode: {interaction_label}")
        if source.get("contact_time_seconds") is not None and not no_contact_beat:
            facts.append(f"the interaction point is reached at {float(source['contact_time_seconds']):g}s")
        # contact_point and primary_feedback are often the same authored sentence ("唯一接触：…"); stating
        # it twice costs runes and teaches the model nothing.  One statement covers both facts.
        contact_point = str(translated.get("contact_point") or "").strip()
        feedback = str(evidence.get(f"{prefix}.PRIMARY_FEEDBACK") or "").strip()
        if contact_point:
            facts.append(f"Contact point: {contact_point}")
        if source.get("primary_feedback") and feedback and _condense_ws(feedback) != _condense_ws(contact_point):
            facts.append(f"primary feedback: {feedback}")
        facts.append(f"It ends at {translated['exit_state']}")
        # The beat's ACTION is stated by the shot list itself, move by move — that is what COMBAT_MOTION_V1
        # replaces.  Repeating the run-on sentence above the list would say it twice, blow the 10 000-rune
        # prompt limit, and hand the model the very phrasing that made it hold the contact and slide.
        line = f"{head} {'; '.join(f for f in facts if f)}.\n{ladder_text}"
        evidence[f"{prefix}.ACTION"] = ladder_text
        evidence[f"{prefix}.SHOT_LIST"] = ladder_text
        first_shot = (ladder_facts.get("COMBAT_SHOTS") or [{}])[0]
        evidence[f"{prefix}.FORCE_ORIGIN"] = str(first_shot.get("move") or force_origin)
        if shared_clauses is not None:
            shared_clauses.add(entry_state)
            shared_clauses.add(str(translated["exit_state"]))
    else:
        line += f". End at {translated['exit_state']}."
    raw = str(source.get("dialogue") or "").strip()
    if raw:
        speaker, separator, words = _dialogue_partition(raw, language)
        if not separator or not words.strip() or dialogue_binding is None:
            raise ValueError(f"DIALOGUE_SPEAKER_BINDING_INVALID:{raw}")
        literal = f"<d>[{DIALOGUE_LANGUAGE_TAGS[language]}] {words.strip()}</d>"
        label = str(dialogue_binding["provider_entity_label"])
        subject = str(dialogue_binding["subject_token"])
        image_slot = str(dialogue_binding["image_slot"])
        speaker_slot = str(dialogue_binding["speaker_slot"])
        audio_slot = str(dialogue_binding["audio_slot"])
        if dialogue_binding.get("visible_speaker"):
            line += (
                f" {label} ({subject}, identity {image_slot}, lip owner {speaker_slot}, fixed voice {audio_slot}) "
                f"opens the mouth in sync and says exactly once {literal}."
            )
            if not positive_single_subject:
                line += " All other people keep their mouths closed."
        else:
            line += (
                f" Offscreen {label} ({subject}, identity reference {image_slot}, voice owner {speaker_slot}, "
                f"fixed voice {audio_slot}) says exactly once {literal}; "
                "do not show the offscreen speaker; all visible people keep their mouths closed."
            )
        evidence[f"{prefix}.DIALOGUE"] = literal
        pace = delivery_clause(source, "EN")
        # director units (CAMERA_GRAMMAR_V1): the writer's performance replaces the brisk canned clause
        directed = _performance_direction(performance)
        if directed:
            # VOICE_MANNER_ONLY_V1: never beside the literal; assemble() states it with the voice binding
            note = voice_manner(_plain_en(re.sub(r"[<>\[\]]", "", str(performance.get("delivery_en") or "")), 400),
                                words)
            felt = re.sub(r"^Performance: |\. Natural human speech.*$", "",
                          _performance_direction({**performance, "delivery_en": ""}))
            felt = ", ".join(x for x in (felt, *(en for zh, en in _MANNER_EMOTION_EN
                                                if zh in str(performance.get("emotion") or ""))) if x)
            pace = ", ".join(x for x in (felt, note[:1].lower() + note[1:]) if x) or "natural"
            pace = (f"{label}'s {VOICE_MANNER_HEAD}: {pace}; natural human speech with real breaths and pauses, "
                    "clear rises and falls in pitch and volume")
            evidence[f"{prefix}.DIALOGUE_DELIVERY"] = pace
            line += f" {AFTER_THE_LINE.format(who=label)}"
        elif pace:
            line += " " + pace
            evidence[f"{prefix}.DIALOGUE_DELIVERY"] = pace
        evidence[f"{prefix}.DIALOGUE_SPEAKER"] = speaker.strip()
        evidence[f"{prefix}.CROSSMODAL_BINDING"] = (
            f"{subject}={image_slot}={speaker_slot}={audio_slot}"
        )
        units = len(_ES_WORD.findall(words)) if language == "es" else len(_CJK.findall(words))
        if locked_dialogue_policy and units <= SHORT_LINE_MAX_UNITS.get(language, SHORT_LINE_MAX_CHARS):
            # F4/F8 2026-10-30: H3 squeezed 2–4 character lines into 0.4–0.8 s; give them breathing room
            line += " " + SHORT_LINE_CLAUSE
            evidence[f"{prefix}.SHORT_LINE_DELIVERY"] = SHORT_LINE_CLAUSE
    elif locked_dialogue_policy and unit_has_dialogue:
        # K138 (Roger 2026-10-30 item 1a): H3 vocalises a beat that carries no dialogue literal — babble,
        # English or homophone gibberish — unless told, beat by beat, that nobody speaks here
        who = speaker_label or "every visible person"
        clause = (NO_SPEECH_BEAT_MOUTH_ACTION_CLAUSE if scripted_mouth_action(translated)
                  else NO_SPEECH_BEAT_CLAUSE).format(who=who)
        line += " " + clause
        evidence[f"{prefix}.NO_SPEECH"] = clause
    # A ladder beat's per-shot syntax already carries the movement; repeating the unit-wide microexpression,
    # body-sync and continuity bridge under the last shot of every beat cost E15 VU-020 ~750 runes of the
    # 10 000 budget for no new instruction.  They are stated once, on the unit's first ladder beat.  The
    # coverage evidence always carries the authored text: that text IS in the prompt (on that first beat),
    # and the gate matches it against the whole prompt, not against this beat's own line.
    if source.get("microexpression_cue"):
        micro = translated["microexpression_cue"]
        # Identical text is stated once and referred to afterwards; different text is always written out.
        evidence[f"{prefix}.MICROEXPRESSION"] = micro
        if shared_clauses is not None and micro in shared_clauses:
            pass  # already written out on an earlier beat; the gate matches over the whole prompt
        else:
            if shared_clauses is not None and len(micro) >= 40:
                shared_clauses.add(micro)
            line += f" Microexpression: {micro}."
    if source.get("body_sync_cue"):
        body_sync = translated["body_sync_cue"]
        evidence[f"{prefix}.BODY_SYNC"] = body_sync
        if shared_clauses is not None and body_sync in shared_clauses:
            pass
        else:
            if shared_clauses is not None and len(body_sync) >= 40:
                shared_clauses.add(body_sync)
            line += f" Body synchronization: {body_sync}."
    if source.get("internal_transition_after"):
        bridge = translated["internal_transition_after"]
        if ladder_text:
            # The authored bridge quotes the previous beat's final state and this beat's opening state — both
            # of which are already on the page ("It ends at …" here, "From …" on the next line).  Restating
            # them cost E15 VU-020 ~5 400 of its 10 000 runes and pushed three fight units over the limit.
            bridge = ("then it continues into the next beat without resetting, starting exactly from the state "
                      "this one ends in (D-68)")
        evidence[f"{prefix}.INTERNAL_TRANSITION_AFTER"] = bridge
        # The compacted ladder bridge is now one stock sentence, so writing it under every beat's last shot
        # repeated it verbatim (E15 VU-020: 3 × 118 runes, its last ~380 over the limit).  Once is enough —
        # the gate matches the evidence against the whole prompt.
        if shared_clauses is None or bridge not in shared_clauses:
            line += f" Then bridge into the next beat: {bridge}."
            if shared_clauses is not None:
                shared_clauses.add(bridge)
    return line, evidence


#: Period lock for H3 units below visual_culture_contract.ACTIVE_FROM_EPISODE.  The qingshan block
#: (prompt_block_en) spells the qingshan profile's Northern-Song wuxia/armour prose; the SD2 renderer already
#: renders it only for the episodes that contract governs (sd2_provider_prompt_renderer._vc_prompt_block_for_unit),
#: but H3 rendered it for every unit — so a Qing-era Jiangnan NALU drama (2026-10-16) and the Song apothecary
#: of 青灯巷 E02 both got "Northern Song Chinese wuxia ... lamellar armor".  Below that episode the line's own
#: era comes from the references and the bound English facts; this lock only names what to avoid.
H3_NEUTRAL_PERIOD_LOCK = (
    "EAST-ASIAN PERIOD VISUAL LOCK: keep the period, architecture, dress and props exactly as the reference "
    "images and the described facts show; real materials, soft motivated light, muted natural palette. Never "
    "European medieval/Gothic, Western plate armor or knight helmets, heraldry, black-gold Western fantasy or "
    "game-poster light, teal-orange grade, or modern objects."
)


#: Lock for a line whose writer authored its own world (not an East-Asian period drama): the
#: references and bound facts still carry the era; nothing names a culture or bans modern objects.
#: Twelve Gazes E01 (2026-10-21, near-future English line) got the East-Asian period lock and its
#: semantic review failed 15 prompts for a field jacket and modern props the script requires.
H3_AUTHORED_WORLD_LOCK = (
    "WORLD VISUAL LOCK: keep the world, era, architecture, costume and props exactly as the reference "
    "images and the described facts show; real materials, soft motivated light, natural grade. Never drift "
    "into another era, culture or genre than the references show; no game-poster light, no teal-orange grade."
)


def authored_world(unit: dict[str, Any]) -> bool:
    """True when the H3 lock must follow the writer's own world instead of the East-Asian period lock.

    ``visual_culture_contract.era_lock`` decides when authored ("AUTHORED_WORLD" / "EAST_ASIAN_PERIOD"), at
    any episode; otherwise an English-dialogue line below ACTIVE_FROM_EPISODE is an authored world and every
    other line keeps its legacy lock (visual_culture_contract.is_authored_world).
    """
    try:
        from tools.visual_culture_contract import is_authored_world
    except ImportError:  # pragma: no cover - direct-script import path
        from visual_culture_contract import is_authored_world
    match = re.search(r"(?:^|[^A-Z])E(\d+)", str(unit.get("episode") or unit.get("unit_id") or "").upper())
    return is_authored_world(unit.get("visual_culture_contract"), dialogue_language=unit.get("dialogue_language"),
                             episode_number=int(match.group(1)) if match else None)


def h3_visual_culture_block(unit: dict[str, Any]) -> str:
    """The period / world lock line; an anime unit (render_style) gets the same lock in anime wording."""
    block = _h3_visual_culture_block(unit)
    return _render_style.anime_lock(block, _render_style.look_of(unit)) if _render_style.is_anime(unit) else block


def _h3_visual_culture_block(unit: dict[str, Any]) -> str:
    try:
        from tools.visual_culture_contract import ACTIVE_FROM_EPISODE
    except ImportError:  # pragma: no cover - direct-script import path
        from visual_culture_contract import ACTIVE_FROM_EPISODE
    # the declared world wins over the episode number: an AUTHORED_WORLD contract at E54+ used to get
    # "Look: EAST-ASIAN PERIOD VISUAL LOCK: Northern Song ..." in a stamped English prompt
    if authored_world(unit):
        return H3_AUTHORED_WORLD_LOCK
    match = re.search(r"(?:^|[^A-Z])E(\d+)", str(unit.get("episode") or unit.get("unit_id") or "").upper())
    if match and int(match.group(1)) >= ACTIVE_FROM_EPISODE:
        return visual_culture_prompt_block(unit.get("visual_culture_contract"))
    return H3_NEUTRAL_PERIOD_LOCK


def _with_burn_retry(unit: dict[str, Any], plan: dict[str, Any], text: str,
                     receipt: dict[str, Any]) -> tuple[str, dict[str, Any]]:
    """S6 burned-text retry (tools/h3_burn_retry.py, line owner 2026-11-19): a unit carrying ``h3_burn_retry`` = n
    gets the retry-indexed "picture stays clean" sentence as its last line (the boundary checks are re-run on the
    result; a sentence that would break them or the rune limit is skipped and recorded).  Absent: unchanged."""
    try:
        from tools import h3_burn_retry as _br
    except ModuleNotFoundError:  # pragma: no cover
        import h3_burn_retry as _br  # type: ignore
    text, receipt = _fit_reserve(plan, text, receipt)
    index = _br.retry_index(unit)
    if not index:
        return _with_final_fix(unit, plan, text, receipt)
    uid = str(plan["unit_id"])
    # after a reference-sheet leak (h3_reference_sheet_guard, 2026-11-21) the sheet variant of the retry sentence
    sheet = bool(unit.get("h3_reference_sheet_crop"))
    # after a camera wobble (tools/h3_camera_wobble, KO E05 2026-11-21) the locked-off variant of the retry sentence
    wobble = bool(unit.get("h3_camera_wobble_retry")) and not sheet
    varied = _br.apply_retry_sentence(text, index, sheet, wobble)
    failures = _addition_failures(varied, uid)
    if failures and set(failures) == {"PROVIDER_RUNE_LIMIT"}:
        # REDO_REVISION_FITS_V1: the burned-text retry sentence is the retry's whole point -- the generic redo
        # sentences and earlier review corrections give way before it is skipped (焚骨宴 E10 sweep, 2026-12-12)
        made, _dropped = _room_for(unit, text, _br.retry_sentence(index, sheet, wobble), uid,
                                   add=lambda base: _br.apply_retry_sentence(base, index, sheet, wobble))
        if made is not None:
            varied, failures = made, []
    if failures:
        return _with_final_fix(unit, plan, text, {
            **receipt, "h3_burn_retry": {"retry": index, "sentence": "SKIPPED", "failures": failures[:6]}})
    return _with_final_fix(unit, plan, varied, {
        **receipt, "h3_burn_retry": {"retry": index, "sentence": _br.retry_sentence(index, sheet, wobble),
                                     **({"reference_sheet_crop": True} if sheet else {}),
                                     **({"camera_wobble": True} if wobble else {})},
        "prompt_budget": measure_prompt(varied, source_id=uid, model_family="MINIMAX_H3")})


def _fit_reserve(plan: dict[str, Any], text: str, receipt: dict[str, Any]) -> tuple[str, dict[str, Any]]:
    """ADDITION_RESERVE_V1 (焚骨宴 E13 S6, 2026-12-15): the base prompt, before any addition, compiled to the provider
    limit less the addition reserve (tools/h3_prompt_fit.fit_to_budget: restated boilerplate first, then
    restatements; never story, dialogue, delivery or identity).  Four E13 S6 blockers (#621 #627 #635 #639) were the
    same thing: the first take used the whole 10 000 runes, so each redo correction, burned-text retry sentence and
    final-fix sentence had to evict another or be squeezed by ad-hoc trims.  Within the budget: byte-identical."""
    fitted, trims = _prompt_fit.fit_to_budget(text)
    if not trims:
        return text, receipt
    budget = _prompt_fit.first_take_budget()
    return fitted, {**receipt, "h3_addition_reserve": {
        "runes_before": len(text), "runes_after": len(fitted), "budget": budget,
        "reserve": _PROVIDER_RUNE_LIMIT - budget, "trims": trims, "over_budget": max(0, len(fitted) - budget)},
        "prompt_budget": measure_prompt(fitted, source_id=str(plan["unit_id"]), model_family="MINIMAX_H3")}


def apply_redo_revision(text: str, revision: dict[str, Any] | None) -> tuple[str, dict[str, Any] | None]:
    """``text`` revised by a quality redo's corrections (``h3_redo_revision`` {findings, sentences}; owner
    2026-12-06, tools/redo_prompt_revision.py): the contradicting phrasing removed and the corrections appended as
    the marked block.  Deterministic (the S6 finalization receipt re-applies it to the approved prompt).  Returns
    (text, note) -- note None when there is no revision."""
    if not isinstance(revision, dict) or not revision.get("sentences"):
        return text, None
    try:
        from tools import redo_prompt_revision as _rev
    except ModuleNotFoundError:  # pragma: no cover
        import redo_prompt_revision as _rev  # type: ignore
    corrections = [{"finding": str(f or ""), "sentence": str(s)}
                   for f, s in zip(list(revision.get("findings") or []) + [""] * 99, revision["sentences"]) if s]
    res = _rev.revise(text, corrections, head=_rev.HEAD_EN)
    return res["text"], {"status": res["status"], "changes": res["changes"]}


def _fits(text: str) -> bool:
    """Whether ``text`` fits the provider rune limit once its boilerplate is trimmed (tools/h3_prompt_fit)."""
    return len(_prompt_fit.fit_to_limit(text, _PROVIDER_RUNE_LIMIT)[0]) <= _PROVIDER_RUNE_LIMIT


def _addition_failures(candidate: str, uid: str) -> list[str]:
    """Boundary checks of a text with a sentence added (burn retry / redo revision / final fix).  The rune limit is
    judged after the boilerplate trim the final render applies (_fit_final), so a correction is never skipped for
    length while restated boilerplate could make room for it (焚骨宴 E08 VU-005, 2026-12-10)."""
    out = [*validate_provider_prompt_boundary(candidate, source_id=uid, model_family="MINIMAX_H3")["failures"],
           *validate_h3_provider_text_boundary(candidate, source_id=uid)["failures"]]
    return out + ([] if _fits(candidate) else ["PROVIDER_RUNE_LIMIT"])


def _fit_corrections(unit: dict[str, Any], text: str, sentences: list[str], uid: str,
                     head: str) -> tuple[str, list[str]]:
    """REDO_REVISION_FITS_V1: (text with as many corrections as fit, the corrections kept).  The generic redo-finding
    sentences (h3_provider_english_contract.REDO_FINDING_SENTENCES) leave the text first; then the corrections are
    added in their order while the result passes every boundary check after the boilerplate trims."""
    base = text
    try:
        generic = list(redo_finding_sentences(unit)) + list(REDO_FINDING_SENTENCES.values())
    except Exception:  # noqa: BLE001
        generic = []
    for sentence in dict.fromkeys(g for g in generic if g):
        for form in (" " + sentence, sentence + " ", sentence):
            if form in base:
                base = base.replace(form, "", 1)
                break
    kept: list[str] = []
    best = ""
    for sentence in sentences:
        trial = base.rstrip("\n") + "\n\n" + head + "\n" + "\n".join(kept + [sentence]) + "\n"
        if not _addition_failures(trial, uid):
            kept.append(sentence)
            best = trial
    return (best or text), kept


def _with_redo_revision(unit: dict[str, Any], plan: dict[str, Any], text: str,
                        receipt: dict[str, Any]) -> tuple[str, dict[str, Any]]:
    """The quality-redo corrections (``h3_redo_revision``), after any burn-retry sentence and before a final-fix
    sentence; boundary checks re-run (the rune limit after the boilerplate trim) -- a revision that would break them
    falls back to the corrections appended without removals, else is skipped and recorded.  A revision whose
    sentences the prompt already states (a renderer's own redo-finding sentence) leaves the text unchanged.
    Absent: unchanged."""
    revision = unit.get("h3_redo_revision")
    varied, note = apply_redo_revision(text, revision)
    if note is None:
        return text, receipt
    uid = str(plan["unit_id"])
    if varied == text:  # nothing to add or remove: the prompt already carries every correction
        return text, {**receipt, "h3_redo_revision": {**note, "mode": "ALREADY_PRESENT"}}
    failures = _addition_failures(varied, uid)
    if failures:
        try:
            from tools import redo_prompt_revision as _rev
        except ModuleNotFoundError:  # pragma: no cover
            import redo_prompt_revision as _rev  # type: ignore
        missing = [s for s in revision["sentences"] if s and s not in text]
        if not missing:
            return text, {**receipt, "h3_redo_revision": {**note, "mode": "ALREADY_PRESENT"}}
        appended = text.rstrip("\n") + "\n\n" + _rev.HEAD_EN + "\n" + "\n".join(missing) + "\n"
        if not _addition_failures(appended, uid):
            varied, note, failures = appended, {**note, "mode": "APPEND_ONLY"}, []
        elif failures == ["PROVIDER_RUNE_LIMIT"] or set(_addition_failures(appended, uid)) == {"PROVIDER_RUNE_LIMIT"}:
            # REDO_REVISION_FITS_V1 (焚骨宴 E10-VU-001, 2026-12-12): a long SCENE_CHUNK prompt (9 998 runes) had no room
            # for the review's three corrections, the revision was SKIPPED and the paid redo went out as the same
            # request.  The review's own corrections outrank the engine's generic redo-finding sentences (they say the
            # same thing, less precisely): those go first, then the corrections are kept in order as far as they fit
            # after the boilerplate trims -- never silently dropped as a whole.
            fitted, kept = _fit_corrections(unit, text, missing, uid, _rev.HEAD_EN)
            if kept:
                varied, failures = fitted, []
                note = {**note, "mode": "FIT_GENERIC_DROPPED" if len(kept) == len(missing) else "FIT_PARTIAL",
                        "kept": len(kept), "dropped": [s[:80] for s in missing if s not in kept]}
            else:
                # REDO_REVISION_COMPACT_V1: no full correction fits -> their short forms, as far as they fit
                short = _rev.compact_sentences(revision.get("findings"))
                fitted, kept = _fit_corrections(unit, text, short, uid, _rev.HEAD_COMPACT_EN) if short else (text, [])
                if kept:
                    varied, failures = fitted, []
                    note = {**note, "mode": "FIT_COMPACT", "kept": len(kept), "compact": kept,
                            "dropped": [s[:80] for s in missing]}
    if failures:
        return text, {**receipt, "h3_redo_revision": {"status": "SKIPPED", "failures": failures[:6]}}
    return varied, {**receipt, "h3_redo_revision": note,
                    "prompt_budget": measure_prompt(varied, source_id=uid, model_family="MINIMAX_H3")}


def _fit_final(plan: dict[str, Any], text: str, receipt: dict[str, Any]) -> tuple[str, dict[str, Any]]:
    """The last step of every H3 render: a prompt over the provider rune limit (a long multi-speaker chunk plus a redo
    sentence, an inherited frame, a long location) has its restated boilerplate trimmed in the fixed priority order
    of tools/h3_prompt_fit -- story, dialogue, delivery and identity are never trimmed.  Within the limit:
    byte-identical.  Still over: the last-resort trims (repeated names, voice tail); then returned as is and the
    compile's rune gate reports it."""
    fitted, trims = _prompt_fit.fit_to_limit(text, _PROVIDER_RUNE_LIMIT, last_resort=True)
    if not trims:
        return text, receipt
    uid = str(plan["unit_id"])
    return fitted, {**receipt, "h3_prompt_fit": {"runes_before": len(text), "runes_after": len(fitted),
                                                 "limit": _PROVIDER_RUNE_LIMIT, "trims": trims},
                    "prompt_budget": measure_prompt(fitted, source_id=uid, model_family="MINIMAX_H3")}


def _room_for(unit: dict[str, Any], text: str, sentence: str, uid: str,
              add: Any = None) -> tuple[str | None, list[str]]:
    """ADDITIONS_FIT_FIRST_V1: (text with the addition, what gave way) once it passes every boundary check after the
    boilerplate trims: first the generic redo-finding sentences, then the earlier review corrections last-first;
    (None, []) when even that is not enough.  ``add(base)`` places the addition (default: ``sentence`` as the last
    line; the burned-text retry puts its own first and marks the dialogue literals)."""
    try:
        from tools import redo_prompt_revision as _rev
    except ModuleNotFoundError:  # pragma: no cover
        import redo_prompt_revision as _rev  # type: ignore

    def with_sentence(base: str) -> str:
        if add is not None:
            return add(base)
        core = base.rstrip("\n")
        return core + "\n" + sentence + base[len(core):]

    dropped: list[str] = []
    base = text
    for generic in dict.fromkeys(list(redo_finding_sentences(unit)) + list(REDO_FINDING_SENTENCES.values())):
        for form in (" " + generic, generic + " ", generic):
            if generic and form in base:
                base = base.replace(form, "", 1)
                dropped.append("generic:" + generic[:40])
                break
    if not _addition_failures(with_sentence(base), uid):
        return with_sentence(base), dropped
    head = _rev.HEAD_EN
    if head in base:
        before, _, block = base.partition(head)
        lines = [ln for ln in block.strip("\n").split("\n") if ln.strip()]
        # REDO_REVISION_COMPACT_V1 for the room (焚骨宴 E13-VU-005 final fix, 2026-12-15): the earlier corrections first
        # shrink to their short forms (as many as fit, in order) before any is dropped whole -- dropping them all left
        # the take without the correction the submitter binds it to
        revision = unit.get("h3_redo_revision") if isinstance(unit.get("h3_redo_revision"), dict) else {}
        short = _rev.compact_sentences(revision.get("findings"))
        for k in range(len(short), 0, -1):
            trial = before.rstrip("\n") + "\n\n" + _rev.HEAD_COMPACT_EN + "\n" + "\n".join(short[:k]) + "\n"
            if not _addition_failures(with_sentence(trial), uid):
                return with_sentence(trial), dropped + ["compacted:" + str(k)]
        while lines:
            gone = lines.pop()
            dropped.append("correction:" + gone[:60])
            trial = before.rstrip("\n") + ("\n\n" + head + "\n" + "\n".join(lines) if lines else "") + "\n"
            if not _addition_failures(with_sentence(trial), uid):
                return with_sentence(trial), dropped
    return None, []


def _with_final_fix(unit: dict[str, Any], plan: dict[str, Any], text: str,
                    receipt: dict[str, Any]) -> tuple[str, dict[str, Any]]:
    """Final fix round redo (lines/nalu/runtime/tools/final_fix_round.py, owner 2026-11-20): a unit carrying
    ``h3_final_fix`` = {kind, sentence} gets that sentence (burned text / costume colours pinned from the identity
    card / face lock) as its last line, after any burn-retry sentence; boundary checks re-run, a sentence that would
    break them or the rune limit is skipped and recorded.  Absent: unchanged."""
    text, receipt = _with_redo_revision(unit, plan, text, receipt)
    fix = unit.get("h3_final_fix")
    sentence = str(fix.get("sentence") or "") if isinstance(fix, dict) else ""
    if not sentence:
        return _fit_final(plan, text, receipt)
    uid = str(plan["unit_id"])
    core = text.rstrip("\n")
    varied = text if sentence in text else core + "\n" + sentence + text[len(core):]
    failures = _addition_failures(varied, uid)
    note = {"kinds": list(fix.get("kinds") or [fix.get("kind")]), "round": fix.get("round")}
    if failures and set(failures) == {"PROVIDER_RUNE_LIMIT"}:
        # REDO_REVISION_FITS_V1 for the final fix (焚骨宴 E10-VU-001, 2026-12-12): the final-fix sentence (burned text
        # + skin, the owner's must-fix classes) was SKIPPED on a long chunk prompt and the paid final-fix take went out
        # without it.  It outranks the generic redo sentences and an earlier take's review corrections: those give way
        # (the corrections last-first) until it fits.
        made, dropped = _room_for(unit, text, sentence, uid)
        if made is not None:
            varied, failures = made, []
            note = {**note, "made_room": dropped}
    if failures:
        return _fit_final(plan, text, {**receipt, "h3_final_fix": {**note, "sentence": "SKIPPED",
                                                                   "failures": failures[:6]}})
    return _fit_final(plan, varied, {**receipt, "h3_final_fix": {**note, "sentence": sentence},
                                     "prompt_budget": measure_prompt(varied, source_id=uid, model_family="MINIMAX_H3")})


def _render_scene_chunk(unit: dict[str, Any], plan: dict[str, Any], contract: dict[str, Any],
                        crossmodal_rows: list[dict[str, Any]]) -> tuple[str, dict[str, Any]]:
    """tools/h3_scene_chunk.render_unit + the receipt every paid-boundary check reads (coverage = the chunk's own:
    every line verbatim in one <d>, every shot marker, every voice; English boundary; prompt budget)."""
    uid = str(plan["unit_id"])
    text, extra = _scene_chunk.render_unit(unit, plan, contract, crossmodal_rows)
    h3_boundary = validate_h3_provider_text_boundary(text, source_id=uid)
    if h3_boundary["status"] != "PASS":
        raise ValueError(";".join(h3_boundary["failures"]))
    chunk_cov = extra["scene_chunk_coverage"]
    return text, {
        "schema": SCHEMA, "status": "PASS", "unit_id": uid, "model_family": "MINIMAX_H3",
        "h3_prompt_profile": "SCENE_CHUNK", "h3_unit_model": "SCENE_CHUNK",
        "immutable_contract_sha256": plan["immutable_contract_sha256"],
        "execution_semantics_sha256": plan["execution_semantics_sha256"],
        "camera_language_selection": plan.get("camera_language_selection"),
        "motion_density_gate": plan.get("motion_density_gate"),
        "provider_semantic_coverage_receipt": {**chunk_cov, "status": chunk_cov["status"]},
        "provider_boundary": {"status": "PASS"}, "h3_english_boundary": h3_boundary,
        "prompt_budget": measure_prompt(text, source_id=uid, model_family="MINIMAX_H3"),
        "scene_chunk": {k: v for k, v in extra.items() if k != "scene_chunk_coverage"},
    }


def render_h3_prompt(unit: dict[str, Any], plan: dict[str, Any]) -> tuple[str, dict[str, Any]]:
    uid = str(plan["unit_id"])
    language = str(unit.get("dialogue_language") or "zh")
    if language not in DIALOGUE_LANGUAGE_TAGS:
        raise ValueError(f"{uid}:H3_DIALOGUE_LANGUAGE_UNSUPPORTED:{language}")
    profile = str(unit.get("h3_prompt_profile") or "").strip()
    # The image presubmit gate and the projection carry the same flag under two
    # other spellings; normalize so one value reaches all three.
    positive_single_subject = is_single_subject_mode(profile)
    tight_pov_single_subject = is_tight_pov_mode(profile)
    # CAMERA_GRAMMAR_V1 units always serialize the authored start/end framing: the per-episode policy row
    # (H3 from E64) left every new series' early episodes on the legacy line that drops framing and tells
    # a LOCKED shot to 'execute the declared move once' (urban lab E01 2026-10-23: pans lost a subject).
    scoped = shot_scope_active(unit, plan) or director_active(unit, plan)
    refs = unit.get("reference_images") or []
    if not refs or len(refs) > 9:
        raise ValueError(f"{uid}:H3_REFERENCE_COUNT_OUT_OF_RANGE:{len(refs)}")
    contract = require_h3_provider_english_contract(unit, plan)
    crossmodal = plan.get("h3_crossmodal_speaker_binding") or {}
    if crossmodal.get("status") not in {"PASS", "NOT_APPLICABLE"}:
        raise ValueError(";".join(crossmodal.get("failures") or [f"H3_CROSSMODAL_BINDING_INVALID:{uid}"]))
    crossmodal_rows = crossmodal.get("bindings") or []
    if _scene_chunk.is_chunk_unit(unit):
        # SCENE_CHUNK (owner 2026-11-30, lab E20 v3/v4): one multi-shot, multi-speaker call per 10-15 s of a scene
        return _with_burn_retry(unit, plan, *_render_scene_chunk(unit, plan, contract, crossmodal_rows))
    crossmodal_by_speaker = {
        str(row.get("speaker") or "").strip(): row for row in crossmodal_rows
    }
    reference_lines = []
    sequence_by_path = {
        str(row.get("path") or ""): row
        for row in unit.get("reference_image_sequence") or []
        if row.get("path") and str(row.get("entity_id") or "").startswith("CHAR-")
    }
    scope_bindings = {
        int(row["reference_index"]): row
        for row in (unit.get("provider_scope_projection") or {}).get("reference_identity_bindings") or []
        if row.get("reference_index") is not None
    }
    scope = unit.get("provider_scope_projection") or {}
    # Director units: a reference without its own provider label (e.g. the continuity-derived opening
    # frame) takes the same English name the unit's other bindings use, never the raw CHAR-* id.
    director_labels = _entity_labels(unit, plan) if director_active(unit, plan) else {}
    face_only = face_only_identity_paths(unit)
    for index, raw_ref in enumerate(refs, 1):
        ref = raw_ref if isinstance(raw_ref, dict) else {"path": str(raw_ref)}
        # E12 2026-10-30: a pixel-crop identity transport is a face crop of a costumed source card;
        # locking wardrobe from it put the card's robe and crown on every clip.
        face_crop = str(ref.get("path") or "") in face_only and index != 1
        locks = ("lock this entity's face, age, hair, body and wardrobe")
        # Index binding is authoritative.  Path lookup is compatibility-only:
        # different role references may legitimately share one source image.
        bound = scope_bindings.get(index) or sequence_by_path.get(str(ref.get("path") or ""), {})
        ref = {**bound, **ref}
        entity = str(ref.get("provider_entity_label")
                     or director_labels.get(str(ref.get("entity_id") or "").strip())
                     or ref.get("entity_id") or "").strip()
        if face_crop:
            # Where the costume comes from must be an image that actually contains this character:
            # the opening frame only when it shows him, else another non-crop reference bound to the
            # same entity, else the written wardrobe text (never another person's costume).
            wardrobe_from = face_crop_wardrobe_source(
                unit, refs, index, str(ref.get("entity_id") or "").strip(), entity, face_only)
            locks = (FACE_ONLY_LOCK.format(first=wardrobe_from) if wardrobe_from
                     else FACE_ONLY_LOCK_TEXT_ONLY)
        state_lock = "" if face_crop or not director_active(unit, plan) else wardrobe_state_lock(
            unit, refs, index, str(ref.get("entity_id") or "").strip(), entity)
        locks = state_lock or locks
        role = str(ref.get("role") or "REFERENCE").strip()
        binding_role = str(bound.get("binding_role") or "")
        role_is_identity = binding_role == "IDENTITY" or (
            not binding_role
            and str(bound.get("entity_id") or ref.get("entity_id") or "").startswith("CHAR-")
        )
        # An OPENING-COMPOSITION slot carries no identity: it is the frame the clip opens on, and
        # its own label is written further down ("@Image1: opening composition, location, camera
        # axis, pose and state").  CONTINUITY_DERIVED_ENTRY_STATE was missing from this set, so a
        # motivated-cut unit (E14 wave 6, VU-004/020/023, since the predecessor fix) labelled its
        # opening keyframe "exclusive identity of CHAR-QINMING" and lost the opening-composition
        # clause E13 still emits.
        if role in {"ADMITTED_NEW_EVENT_ENTRY_STATE", "PREVIOUS_UNIT_FINAL_FRAME", "IDENTITY_OR_PROP_REANCHOR",
                    "CONTINUITY_DERIVED_ENTRY_STATE"}:
            entity = ""
        if entity and not role_is_identity:
            # A geometry / location / prop plate: it carries no face, so it must
            # not be described as an identity lock.  Previously every binding was
            # rendered as "exclusive identity of X", which is what let a plate in
            # the wrong slot read as an identity anchor.
            reference_lines.append(
                f"@Image{index}: exclusive {role} reference for {entity}; bind only that declared role, "
                f"map geometry, material and scale only; define no face and never overwrite a named identity; role={role}."
            )
        elif entity:
            declared_count = int(
                (scope.get("visible_entity_instance_counts") or {}).get(str(ref.get("entity_id") or "")) or 1
            )
            if positive_single_subject:
                reference_lines.append(
                    f"@Image{index}: {entity} is SUBJECT_1; {locks}; role={role}." if face_crop or state_lock
                    else f"@Image{index}: {entity} is SUBJECT_1; preserve this face, age, hair, body, wardrobe, "
                    f"opening pose and architectural background; role={role}."
                )
            elif scoped:
                reference_lines.append(
                    f"@Image{index}: exclusive identity of {entity}; "
                    + (reference_sheet_clause(entity) + "; " if is_reference_sheet(ref) else "")
                    + locks + "; "
                    + instance_cardinality_clauses(entity, declared_count)[-1]
                    + f"; this reference alone does not put {entity} "
                    "in frame, presence and visible range follow each timed beat; "
                    f"never duplicate or assign it to another entity; role={role}."
                )
            else:
                reference_lines.append(
                    f"@Image{index}: exclusive identity of {entity}; {locks}; "
                    + instance_cardinality_clauses(entity, declared_count)[0]
                    + f"; never duplicate or assign it to another entity; "
                    f"role={role}."
                )
        elif index == 1:
            reference_lines.append(
                # FIRST_FRAME_STATED_V1 (ROAN order E01, device 0430, 2026-12-16): "opening composition" let H3 invent
                # its own opening in the dialogue clips (full body, another kitchen, then a push-in towards the
                # keyframe).  The official guide states the picture as the first frame at 0.00 s; worded that way our
                # own H3 tests opened on it 7 of 7 times (2026-12-15).  CAMERA_GRAMMAR_V1 units only.
                f"@Image{index}: the actual first frame of the video at 0.00 seconds: the clip opens on this exact "
                "picture, with its framing, shot size, camera axis, place, people, pose and state, and the action "
                "goes on from it at once; named identity references override uncertain faces."
                if director_active(unit, plan) else
                f"@Image{index}: opening composition, location, camera axis, pose and state; "
                "named identity references override uncertain faces; never copy a static pose."
            )
        elif role == SCENE_LOCATION_REFERENCE_ROLE:
            # SCENE_LOCATION_LOCK_V1 (JA-01 E08): a tail-rejected unit keeps its scene's place in shot / reverse-shot
            reference_lines.append(
                f"@Image{index}: this scene's location, background only: the same place, background, set dressing "
                "and light as this image; it defines no face, pose or person, and anyone shown in it appears in this "
                "clip only if this clip names them."
            )
        elif role == "PREVIOUS_REAL_TAIL_STATE_AUTHORITY" and _locked_dialogue_plan(plan.get("camera_plan") or {}):
            # nalu E13 prompt review: the previous unit's final frame can show people who are not in this clip
            # (a speaker change inside one scene); say what it carries.  Only LOCKED_DIALOGUE_CAMERA_V1 plans,
            # so other lines' prompt bytes are unchanged.
            reference_lines.append(
                f"@Image{index}: previous shot's final frame from the same scene; use it only for location, "
                "lighting, weather and prop state; a person shown in it appears in this clip only if this clip "
                "names them, and never overwrite a named identity."
            )
        else:
            reference_lines.append(
                f"@Image{index}: exclusive {role} reference; bind only that declared role and never overwrite a named identity."
            )
    translated_transition = contract.get("transition") or {}
    # A unit with no projection declares nothing, and the historical rendering
    # for that case is a zero population; several units below the projection
    # gate legitimately have none, so that case keeps its old meaning.  What is
    # no longer tolerated is a projection that exists and still fails to state
    # its population: the old code silently replaced the missing declaration
    # with a count derived from whatever bindings happened to be attached.
    if not scope:
        visible_total = 0
        background_total = 0
        unbound_total = 0
    elif "visible_living_entity_instance_total" not in scope:
        raise ValueError(f"{uid}:H3_PROVIDER_SCOPE_POPULATION_UNDECLARED")
    else:
        visible_total = int(scope.get("visible_living_entity_instance_total") or 0)
        background_total = int(scope.get("background_population_count") or 0)
        unbound_total = int(scope.get("unbound_visible_living_entity_count") or 0)
    if is_director_prompt_v2(unit) and not positive_single_subject:
        # opt-in DIRECTOR_PROMPT_V2 (generation contract h3_prompt_style); every other unit continues below
        # on the V1 path byte-identically.  The single-subject rescue profiles keep their own grammar.
        try:
            from tools.h3_director_prompt_v2 import render_director_v2
        except ModuleNotFoundError:  # pragma: no cover
            from h3_director_prompt_v2 import render_director_v2
        return _with_burn_retry(unit, plan, *render_director_v2(
            unit, plan, contract, crossmodal_rows=crossmodal_rows, language=language,
            visible_total=visible_total, background_total=background_total, unbound_total=unbound_total))
    if positive_single_subject:
        composition = positive_single_subject_composition_clause(tight_pov_single_subject)
        population_scope = (
            composition + "; the closed shallow architectural background preserves the opening image"
            if tight_pov_single_subject
            else composition + "; the shallow architectural background preserves the opening image"
        )
    else:
        population_scope = population_clause(
            visible_total,
            background_population_count=background_total,
            unbound_visible_living_entity_count=unbound_total,
            anonymous_role_descriptors=scope.get("anonymous_role_descriptors") or [],
        )
    source_transition = plan.get("transition") or {}
    description: list[str] = []
    content_window = content_window_clause(plan, "EN")
    if content_window:
        description.append(content_window)
    clause_evidence = {
        "ANCHOR.IDENTITY_PROP": contract["identity_prop_fact"],
        "ANCHOR.SPACE_WEATHER": contract["space_weather_fact"],
    }
    persistent_state_lock = str(contract.get("persistent_state_lock") or "").strip()
    if content_window:
        clause_evidence["PACING.CONTENT_WINDOW"] = content_window
    if persistent_state_lock:
        clause_evidence["CONTINUITY.PERSISTENT_STATE"] = persistent_state_lock
    shot_state_locks = [str(value).strip() for value in contract.get("shot_state_locks") or []]
    for index, value in enumerate(shot_state_locks, 1):
        clause_evidence[f"CONTINUITY.SHOT_STATE.{index}"] = value
    if source_transition.get("incoming"):
        incoming = str(translated_transition.get("incoming") or "").strip()
        if not incoming:
            raise ValueError(f"H3_ENGLISH_CONTRACT_FIELD_MISSING:{uid}:transition.incoming")
        first_entry = str((contract.get("beats") or [{}])[0].get("entry_state") or "")
        if first_entry and _condense_ws(incoming) == _condense_ws(first_entry):
            # The incoming state and the first beat's entry state are the same authored sentence, so the
            # opening order restated the very next line verbatim (E15 VU-020: ~230 of its 10 000 runes).
            description.append("Open directly from the inherited state this unit's first beat starts in, below. "
                               "Do not reset or replay it.")
        else:
            description.append(f"Open directly from the inherited state: {incoming}. Do not reset or replay it.")
        clause_evidence["TRANSITION.INCOMING"] = incoming
    action_beats = (plan.get("action_ir") or {}).get("causal_chains") or plan["beats"]
    visibility_scopes = beat_visibility_scopes(unit, plan) if scoped else []
    visible_speakers = _visible_speaker_ids(plan) if scoped else []
    director_specs = (unit.get("ordered_prompt_specs") or []) if director_active(unit, plan) else []
    shared_clauses: set[str] = set()
    business_rendered = False
    bili = _bili.active(unit)
    # Which beats render as an action ladder, and which of those is the first: the unit-wide microexpression /
    # body-sync / continuity clauses are stated on that one and referred to from the rest (E15 VU-020 budget).
    ladder_flags = [_ladder_beat(beat) for beat in action_beats]
    first_ladder = ladder_flags.index(True) if any(ladder_flags) else -1
    for beat_number, (source, translated) in enumerate(zip(action_beats, contract["beats"]), 1):
        dialogue_binding = None
        if source.get("dialogue"):
            speaker = _dialogue_partition(str(source.get("dialogue") or ""), language)[0].strip()
            dialogue_binding = crossmodal_by_speaker.get(speaker)
            if dialogue_binding is None:
                raise ValueError(f"H3_DIALOGUE_CROSSMODAL_BINDING_MISSING:{uid}:{speaker}")
        # PERFORMANCE_VARIETY_V1 on the V1 renderer too (JA-01 E08 2026-11-22: every line was "<Name> delivers the
        # line with a clear anime gesture and visible posture change" and H3 raised the same index finger each time):
        # the speaker's concrete business and the listeners' reactions, from the editorial spec of this beat; a
        # generic placeholder action / exit is rebuilt from that business.  No business on the spec -> unchanged.
        spec_action = _spec_action(unit.get("ordered_prompt_specs") or [], source.get("source_index"))
        business = (spec_action.get("performance_business_en")
                    if dialogue_binding is not None and dialogue_binding.get("visible_speaker") else "")
        business_label = str((dialogue_binding or {}).get("provider_entity_label") or "")
        translated, placeholder_replaced = _pv.deplaceholder_beat(translated, business_label, business)
        line, evidence = _beat(
            source,
            translated,
            dialogue_binding=dialogue_binding,
            positive_single_subject=positive_single_subject,
            language=language,
            performance=_spec_performance(director_specs, source.get("source_index")),
            shared_clauses=shared_clauses,
            locked_dialogue_policy=_locked_dialogue_plan(plan.get("camera_plan") or {}),
            unit_has_dialogue=any(b.get("dialogue") for b in action_beats),
            speaker_label=(next((r["provider_entity_label"] for r in crossmodal_rows), None)
                           if len(crossmodal_rows) == 1 else None),
            ladder_first=(beat_number - 1 == first_ladder),
        )
        business_line = _pv.business_sentence(
            business_label, business, [str(r.get("provider_entity_label") or "") for r in crossmodal_rows]
            + [str(v) for v in (unit.get("provider_entity_labels") or {}).values()]) if business else ""
        if bili:  # BILI_V1 (WP4): the speaker's authored lead-in reaction first, the listeners' reaction after
            line = _bili_v1_beat_lines(unit, plan, source, spec_action, dialogue_binding, line, evidence, beat_number)
        if business_line:
            if not placeholder_replaced:
                line += f" {business_line}"
            evidence[f"BEAT.{beat_number}.PERFORMANCE_BUSINESS"] = business_line
            business_rendered = True
            listener_rows = spec_action.get("listener_business_en")
            if isinstance(listener_rows, dict) and not spec_action.get("listener_reaction_en"):
                listener_labels = _entity_labels(unit, plan)
                for cid, phrase in listener_rows.items():
                    sentence = _pv.listener_sentence(listener_labels.get(str(cid), ""), phrase)
                    if sentence:
                        line += f" {sentence}"
                        evidence[f"BEAT.{beat_number}.LISTENER_BUSINESS.{cid}"] = sentence
        if scoped:
            scope_text, scope_evidence = _beat_scope_clauses(
                uid, visibility_scopes[beat_number - 1], visible_speakers[beat_number - 1], beat_number
            )
            line += scope_text
            evidence.update(scope_evidence)
            if director_active(unit, plan) and dialogue_binding is not None:
                gaze = speaker_gaze_clause(unit, dialogue_binding)
                if gaze:
                    line += f" {gaze}"
            if dialogue_binding is not None and dialogue_binding.get("visible_speaker"):
                keep = (
                    f"{dialogue_binding['provider_entity_label']}'s face and mouth stay readable in frame "
                    "while speaking in this beat"
                )
                line += f" {keep}."
                evidence[f"BEAT.{beat_number}.SPEAKER_FACE_VISIBLE"] = keep
        description.append(line)
        clause_evidence.update(evidence)
    # Spatial staging: who faces where, where the listener stands and where the
    # eyes go.  Only emitted for the role rows that declared it; an absent
    # declaration renders nothing and never defaults to mutual eye contact.
    spatial_roles = [
        (role, translated_row)
        for role, translated_row in zip(
            [role for role in (plan.get("role_bindings") or []) if role.get("spatial_dialogue")],
            contract.get("spatial_dialogue") or [],
        )
    ]
    labels = _entity_labels(unit, plan)
    for index, (role, translated_row) in enumerate(spatial_roles, 1):
        speaker = str(role.get("dialogue_speaker") or "")
        listener = str(role.get("dialogue_listener") or "")
        clause = spatial_dialogue_contract.render_en(
            role, translated=translated_row,
            speaker_label=labels.get(str(role.get("shot_id") or ""), speaker),
            listener_label=labels.get(str(role.get("shot_id") or ""), listener),
        )
        if clause:
            description.append(f"Staging: {clause}.")
            clause_evidence[f"SPATIAL_DIALOGUE.{index}"] = clause
    if source_transition.get("outgoing"):
        outgoing = str(translated_transition.get("outgoing") or "").strip()
        if not outgoing:
            raise ValueError(f"H3_ENGLISH_CONTRACT_FIELD_MISSING:{uid}:transition.outgoing")
        # Combat units never end on a "keep micro-motion" instruction (COMBAT_UNIT_DIRECTION_V1 CU3,
        # Roger 2026-11-07): the handoff is the last action, the sound tail is all that lingers.
        last_exit = ""
        if action_beats and contract.get("beats"):
            last_exit = str((contract["beats"][-1] or {}).get("exit_state") or "")
        if last_exit and _condense_ws(outgoing) == _condense_ws(last_exit):
            # The unit's last beat already ends at this exact state ("It ends at <exit>."), so the handoff
            # restates it word for word: E15 VU-020 spent ~230 runes of its budget doing that.  The
            # TRANSITION.OUTGOING fact is still covered — that text is on the page, one line above.
            description.append("End by completing this handoff: the state the last beat ends in above. "
                               "Keep the sound tail.")
        else:
            description.append(f"End by completing this handoff: {outgoing}. Keep the sound tail." if _combat_plan(plan)
                               else f"End by completing this handoff: {outgoing}. Keep natural micro-motion and the sound tail.")
        clause_evidence["TRANSITION.OUTGOING"] = outgoing

    translated_sounds = contract.get("sounds") or {}
    sound_rows: list[str] = []
    for key in ("ambience", "foley", "action_sound"):
        source_rows = (plan.get("sounds") or {}).get(key) or []
        provider_rows = translated_sounds.get(key) or []
        if len(provider_rows) != len(source_rows):
            raise ValueError(f"H3_ENGLISH_CONTRACT_SOUND_COUNT:{uid}:{key}:{len(provider_rows)}!={len(source_rows)}")
        values = [str(value).strip() for value in provider_rows]
        if key in ("action_sound", "foley"):
            # E12 2026-10-31: foley rows quote the beat action verbatim too (~500 duplicate runes on VU-003/011)
            values = _condense_sound_quotes(values, contract.get("beats") or [])
        if key == "foley":
            values = _merge_shot_scoped_rows(values)
        if key == "action_sound":
            values = _collapse_shared_unit_policy(values)
        for index, value in enumerate(values, 1):
            sound_rows.append(value)
            clause_evidence[f"SOUND.{key.upper()}.{index}"] = value

    source_environment = plan.get("environment_motion") or []
    translated_environment = contract.get("environment_motion") or []
    if len(translated_environment) != len(source_environment):
        raise ValueError(
            f"H3_ENGLISH_CONTRACT_ENVIRONMENT_COUNT:{uid}:"
            f"{len(translated_environment)}!={len(source_environment)}"
        )
    environment_rows = [str(value).strip() for value in translated_environment]
    # environment_motion's last clause is "Visible micro-motion matching the on-set sound: <ambience>", which is
    # the ambience row again, word for word (E15 VU-020: 118 runes of its 10 000 budget).  Point at it instead.
    ambience = str(translated_sounds.get("ambience", [""])[0] if translated_sounds.get("ambience") else "").strip()
    if ambience:
        environment_rows = [
            re.sub(r"[^;]*" + re.escape(ambience) + r"[^;]*",
                    " the visible micro-motion matches the ambience stated in overall_soundscape", row)
            if ambience in row else row
            for row in environment_rows
        ]
    for index, value in enumerate(environment_rows, 1):
        clause_evidence[f"ENVIRONMENT_MOTION.{index}"] = value

    voice_rows = []
    for index, row in enumerate(crossmodal_rows, 1):
        line = (
            f"{row['provider_entity_label']} is {row['subject_token']} with identity {row['image_slot']}, "
            f"lip owner {row['speaker_slot']} and exclusive voice {row['audio_slot']}; never reassign this chain"
        )
        voice_rows.append(line)
        # Keep the semantic-coverage key ordinal stable while the actual
        # identity/audio relation is resolved by canonical character id.
        clause_evidence[f"VOICE_BINDING.{index}"] = line
    if not any(beat.get("dialogue") for beat in action_beats):
        if scripted_mouth_action(contract.get("beats")):
            vocal_rule = (
                f"SUBJECT_1 never speaks or forms words; {MOUTH_ACTION_EXEMPTION}."
                if positive_single_subject
                else f"No human speech event; nobody speaks or forms words; {MOUTH_ACTION_EXEMPTION}."
            )
        else:
            vocal_rule = (
                "SUBJECT_1 keeps a naturally closed mouth for the complete clip."
                if positive_single_subject
                else "No human speech event; every visible person keeps the mouth closed for the entire clip."
            )
    else:
        vocal_rule = (
            "SPEAKER_1 performs the literal inside the d-tag as synchronized native speech."
            if positive_single_subject
            else "Only literals inside d-tags may become speech; never vocalize machine metadata."
        )

    camera_receipt: list[dict[str, Any]] = []
    if scoped:
        camera, camera_receipt = _camera_section(unit, plan, contract, action_beats, combat=_combat_plan(plan))
    else:
        camera = _camera(plan.get("camera_plan") or {}, combat=_combat_plan(plan))
    clause_evidence["CAMERA.PLAN"] = camera
    physical_rules = []
    if plan.get("interaction_topology_required"):
        topology = (
            "Every visible hand has one named owner and remains anatomically connected through shoulder, "
            "upper arm, elbow, forearm, wrist, palm, and fingers; no isolated limb, extra limb, severed limb, "
            "reversed joint, fixed-surface penetration, or owner swap"
        )
        physical_rules.append(topology)
        clause_evidence["PHYSICAL.INTERACTION_TOPOLOGY"] = topology
    if plan.get("combat_execution_required"):
        combat = (
            "Execute each combat beat in real time as setup and displacement, one contact or clear evasion, "
            "force feedback, and a new position; no posing, push-hands contact, or still-frame interpolation"
        )
        physical_rules.append(combat)
        clause_evidence["COMBAT.EXECUTION_RULE"] = combat
    wuxia_profile = plan.get("wuxia_combat_profile_selection") or {}
    if wuxia_profile.get("status") == "SELECTED":
        profile_clause = (
            "Wuxia action-camera profile [INFERRED_RECONSTRUCTED_NOT_ORIGINAL]: "
            + str(wuxia_profile.get("prompt_module_en") or "")
            + " This profile only expresses the existing Action-IR and must not add moves, hits, injuries, "
            "effects, winners, losers, dialogue, or story outcomes"
        )
        physical_rules.append(profile_clause)
        clause_evidence["COMBAT.WUXIA_PROFILE_MODULE"] = profile_clause
    # Run the established explicit-content validator.  The returned Chinese
    # prose is intentionally not serialized; H3 receives an equivalent English
    # model-specific styling clause only for explicitly confirmed adults.
    adult_style_source = h3_adult_female_visual_block(unit)
    adult_style = (
        "For every explicitly confirmed adult woman, use a mature, naturally fuller silhouette with "
        "role-appropriate fitted tailoring, a clear waistline, complete period clothing, and tasteful non-explicit styling"
        if adult_style_source else ""
    )
    negatives = (
        [
            "TEXT-FREE FRAME with no captions, labels, signs, letters, numbers, UI, logos, or watermark",
            "Preserve the bound face, wardrobe, body anatomy, map, dry weather, lighting direction, voice and prop ownership",
            "Natural real-time movement without freeze, loop, pose interpolation, unmotivated orbit, or discontinuous spatial jump",
        ]
        if positive_single_subject
        else authored_negatives(unit, plan, contract.get("negative_constraints"),
                                count=not _render_style.is_anime(unit))
    )
    negatives.extend([
        "No identity, wardrobe, prop ownership, map, weather, lighting-direction, or voice drift",
        "No freeze, loop, pose interpolation, unmotivated orbit, or discontinuous spatial jump",
    ])
    if director_active(unit, plan):
        # time of day held for the whole clip (field device …1324 E02 final review: P0 day/night flips inside one
        # shot at 60.8 s / 70.7 s / 88.96 s; the scene's time= is already in the setting line).  Stamped units only.
        negatives.append("No time-of-day change: the light level stays the same from the first frame to the last")
    if wuxia_profile.get("status") == "SELECTED":
        negatives.extend(authored_negatives(unit, plan, wuxia_profile.get("negative_constraints_en"), count=False))
    profile_constraints = {
        "H3_CONCISE_QUOTED_DIALOGUE_REPAIR_V1": "Only the bound named speaker may speak; never add, translate, repeat, or visualize dialogue",
        "H3_MINIMAL_AUDIO_RESCUE_V1": "Repair only the declared native sound; do not rewrite identity, map, action, framing, or timing",
        "H3_ENGLISH_MACHINE_AUDIO_RESCUE_V1": "Never vocalize machine metadata; only tagged source-language dialogue may become speech",
        "H3_CONCISE_COMBAT_REPAIR_V1": "Execute one physical force chain; no push-hands contact, posing, or reference-frame interpolation",
        "H3_OFFICIAL_REF2VA_V1": "References bind only their declared identity, location, prop, and state roles",
        "H3_POSITIVE_SINGLE_SUBJECT_V1": "SUBJECT_1 remains the single composed human figure throughout the shot",
        "H3_TIGHT_POV_SINGLE_SUBJECT_V1": (
            "SUBJECT_1 remains centered in the tight point-of-view close-up throughout the shot; "
            "the frame stays closed on this face and upper torso"
        ),
    }
    if profile in profile_constraints:
        negatives.append(profile_constraints[profile])
    if business_rendered:  # PERFORMANCE_VARIETY_V1 (V1 renderer, JA-01 E08 2026-11-22)
        negatives.append("No " + _pv.NEVER_STOCK)
        if not any(_spec_action(unit.get("ordered_prompt_specs") or [], i + 1).get("performance_business_family")
                   == _pv.POINT_FAMILY for i in range(len(unit.get("ordered_prompt_specs") or []))):
            negatives.append("No " + _pv.NEVER_POINTING)
    anime = _render_style.is_anime(unit)
    # the anime-family look (jp_tv_anime | us_tv_cartoon): the unit's stamp, else the runtime brief / qingshan.json
    look = _render_style.look_of(unit) if anime else None
    genre = _render_style.look_text("H3_GENRE", look) if anime else "live-action short drama"
    if anime:
        negatives.extend(_render_style.look_text("H3_NEGATIVES", look))
    roster_variants = [""]
    insert_without_people = False
    if director_active(unit, plan) and not positive_single_subject:
        people, beings, plain_props = _director_subjects(unit, plan)
        if not people and not beings:
            insert_without_people = True  # no person to duplicate: the anti-duplicate line would invite one
            insert_props = ' and '.join(plain_props) or 'the object described below'
            genre = (_render_style.h3_insert_genre(insert_props, look) if anime else
                     f"a single photographic insert shot of {insert_props}; no people, no hands, no body parts")
        else:
            crowd = bool(background_total or unbound_total or scope.get("anonymous_role_descriptors"))
            labels_now = _entity_labels(unit, plan)
            changed = {labels_now.get(str(m.get("character_id") or "")) or _plain_en(m.get("character"), 80)
                       for spec in unit.get("ordered_prompt_specs") or [] for m in spec.get("cast") or []
                       if wardrobe_state_override(unit, str(m.get("character_id") or ""), str(m.get("character") or ""))}
            roster_variants = [_director_roster(people, beings, crowd=crowd, compact=compact, changed=changed)
                               for compact in (False, True)] + [""]
            held = _bili.held_prop_sentences(unit, _entity_labels(unit, plan)) if bili else []
            if held:  # BILI_V1 (WP4 item 5): the declared props in hand reach the roster, not only an action mention
                roster_variants = [v[:-1] + ". " + ". ".join(held) + "." if v else v for v in roster_variants]

    if director_active(unit, plan) and skin_finish_applies(unit, plan, anime=anime,
                                                           has_people=not insert_without_people):
        negatives.append(SKIN_FINISH_NEGATIVE)
    if director_active(unit, plan) and not anime:  # line owner 2026-11-25 ("AI face")
        negatives.append(TEXTURE_NEGATIVE_NO_PEOPLE if insert_without_people else TEXTURE_NEGATIVE_PEOPLE)
    if director_active(unit, plan) and anime_finish_applies(unit, plan, anime=anime,
                                                            has_people=not insert_without_people):
        negatives.append(anime_finish_negative(look))

    # CAMERA_GRAMMAR_V1 audio hygiene (lab Holmes E01 ASR: reference-sample words echoed into other units,
    # babble after a short line in a long slot, H3-baked music between shots).  Dropped before the roster.
    director_audio = director_active(unit, plan)
    has_dialogue = any(beat.get("dialogue") for beat in action_beats)
    spoken_lines = sum(1 for beat in action_beats if beat.get("dialogue"))
    # provider-expert voice wording replaces the older after-line sentence (CAMERA_GRAMMAR_V1 only)
    voice_hygiene = (ONLY_THIS_LINE if spoken_lines == 1 else ONLY_THESE_LINES) if has_dialogue else NO_VOICE_SILENT

    appearance_line = appearance_anchor_line(unit, plan)

    def assemble(roster: str, extras: bool = False) -> str:
        voice_text = "; ".join(voice_rows) or "No dialogue voice reference is required"
        voice_text += "".join("; " + value for key, value in clause_evidence.items()
                              if key.endswith(".DIALOGUE_DELIVERY") and VOICE_MANNER_HEAD in str(value))
        vocal_text = vocal_rule
        negative_rows = list(negatives)
        if extras:
            if voice_rows:
                voice_text += "; " + _AUDIO_TIMBRE_ONLY
            vocal_text += " " + voice_hygiene
            negative_rows.append(_NO_NATIVE_MUSIC)
        return "\n".join([
        # E12 2026-10-30 (K031, K143): H3 burned dialogue subtitles into 7 of 25 clips while the anti-text rule sat
        # in negative_constraints at the end; stated first, ahead of every action line.
        ANTI_TEXT + ".",
        *([appearance_line] if appearance_line else []),
        "subject_definitions:", *reference_lines,
        "population_scope: " + population_scope + ".",
        *([roster] if roster else []),
        # render_style=anime (JA-01 probe 2026-11-19): the art-style line held 2D cel-shaded anime through the clip
        *([_render_style.look_text("H3_ART_STYLE_LINE", look)] if anime else []),
        f"summary: [reference generation + keyframe completion] {plan['duration_seconds']:g}s {_frame_aspect().framing_phrase(_frame_aspect().unit_aspect(unit))} {genre}; {contract['identity_prop_fact']}; {contract['space_weather_fact']}.",
        "visual_culture: " + h3_visual_culture_block(unit),
        *( ["persistent_state_lock: " + persistent_state_lock + "."] if persistent_state_lock else [] ),
        *( ["shot_state_chain:", *[f"SHOT_{index}: {value}." for index, value in enumerate(shot_state_locks, 1)]] if shot_state_locks else [] ),
        "retention_analysis: @Image1 locks the opening identity and space; later references bind only their declared identity, prop, or result state.",
        "detailed_description:", *description,
        "camera: " + camera + ".",
        "physical_continuity: " + ("; ".join(physical_rules) or "Preserve continuous body ownership and real physical causality") + ".",
        *( ["adult_woman_style: " + adult_style + "."] if adult_style else [] ),
        "environment_motion: " + ("; ".join(environment_rows) or "Background life moves naturally only when motivated by the story; never freeze into a still image") + ".",
        "overall_soundscape: " + ("; ".join(sound_rows) or "Native location ambience, cloth, foley, action contact, and declared dialogue only") + ".",
        "voice_binding: " + voice_text + ".",
        "vocal_rule: " + vocal_text,
        "non_diegetic_music: none unless the structured audio profile explicitly binds a cue.",
        "negative_constraints: " + "; ".join(dict.fromkeys(value.strip().rstrip(".; ") for value in negative_rows if value.strip())) + ".",
        # provider expert: the anti-duplicate rule goes last (CAMERA_GRAMMAR_V1 units only)
        *([NO_DUPLICATE_PEOPLE] if director_audio and not insert_without_people else []),
    ]) + "\n"

    # the director audio lines go first, then the roster is trimmed (looks dropped, then the whole line)
    # rather than ever failing the limit
    variants = ([(roster_variants[0], True)] if director_audio else []) + [(r, False) for r in roster_variants]
    constraint_language = h3_constraint_language(unit) if director_audio else "en"
    # the full appearance line first; when a long unit would exceed the rune limit, the compact line (two traits
    # per character) is tried before the roster is trimmed
    # and, only if even that cannot fit, the prompt without it (the identity references still bind the faces)
    appearance_variants = ([appearance_line, appearance_anchor_line(unit, plan, compact=True), ""]
                           if appearance_line else [""])
    for appearance_line in appearance_variants:
        for roster, extras in variants:
            text = localize_constraints(assemble(roster, extras), constraint_language)
            if len(text) <= _PROVIDER_RUNE_LIMIT:
                break
        if len(text) <= _PROVIDER_RUNE_LIMIT:
            break
    if constraint_language == "zh":
        clause_evidence = {key: localize_constraints(value, "zh") for key, value in clause_evidence.items()}
    boundary = validate_provider_prompt_boundary(text, source_id=uid, model_family="MINIMAX_H3")
    h3_boundary = validate_h3_provider_text_boundary(text, source_id=uid)
    failures = [*boundary["failures"], *h3_boundary["failures"]]
    if failures:
        raise ValueError(";".join(failures))
    coverage = build_semantic_coverage_receipt(
        plan=plan,
        prompt_text=text,
        model_family="MINIMAX_H3",
        clause_evidence=clause_evidence,
    )
    if coverage["status"] != "PASS":
        raise ValueError(";".join(coverage["failures"]))
    shot_scope_receipt: dict[str, Any] = {}
    if scoped:
        scope_failures = [*partial_clause_leaks(text, plan, unit), *locked_camera_move_conflicts(text)]
        if scope_failures:
            raise ValueError(f"{uid}:H3_SHOT_SCOPE_SELF_CHECK:" + ";".join(scope_failures))
        shot_scope_receipt = {"shot_scope": {
            "schema": SHOT_SCOPE_SCHEMA,
            "status": "PASS",
            "partial_visibility_rules": [row for rows in visibility_scopes for row in rows],
            "camera_shots": camera_receipt,
        }}
    return _with_burn_retry(unit, plan, text, {
        "schema": SCHEMA,
        "status": "PASS",
        "unit_id": uid,
        "model_family": "MINIMAX_H3",
        "h3_prompt_profile": profile or "STANDARD",
        "immutable_contract_sha256": plan["immutable_contract_sha256"],
        "execution_semantics_sha256": plan["execution_semantics_sha256"],
        "camera_language_selection": plan["camera_language_selection"],
        "wuxia_combat_profile_selection": wuxia_profile,
        "motion_density_gate": plan["motion_density_gate"],
        "provider_semantic_coverage_receipt": coverage,
        "provider_boundary": boundary,
        "h3_english_boundary": h3_boundary,
        "prompt_budget": measure_prompt(text, source_id=uid, model_family="MINIMAX_H3"),
        **shot_scope_receipt,
        **({"h3_constraint_language": "zh"} if constraint_language == "zh" else {}),
        **({"h3_camera_lock": "strict"} if CAMERA_LOCK_FROZEN_CLAUSE in camera else {}),
    })
