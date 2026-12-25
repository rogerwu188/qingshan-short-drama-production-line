#!/usr/bin/env python3
"""Request / bind the per-unit English contract that MiniMax-H3 prompts are rendered from.

H3 receives English machine text (Chinese only inside ``<d>[Chinese]...</d>`` dialogue), rendered from
``unit["h3_provider_english_contract"]`` — an authored translation of the unit's Chinese execution
plan, bound to that plan by ``execution_semantics_sha256`` (tools/h3_provider_english_contract.py).

The NALU line has no human translator in the loop, so the grouped compiler uses this module:

* ``apply_answers(unit, answers)`` binds an answer whose ``execution_semantics_sha256`` still equals the
  unit's current plan; otherwise it returns a request row (missing, or stale because the Chinese
  source changed) and binds nothing.
* ``request_row(unit)`` is what the translator gets: the Chinese ``source`` and an ``english`` template
  of exactly the shape the renderer validates (beat / sound / shot-state / camera counts included).

The executor fills ``english`` for every requested unit and stores it in the answers file under the
row's ``answer_key`` (``<unit_id>@<first 16 hex of the source sha>``):
``{"schema": ANSWERS_SCHEMA, "units": {<answer_key>: {"execution_semantics_sha256": ..., "english": {...}}}}``;
the next compile binds it.  Keying by source sha lets the planning compile and the post-finalize render
of the same unit (whose execution plans can differ) each keep their own translation.  Nothing here calls a provider.
"""
from __future__ import annotations

import json
import re
from copy import deepcopy
from pathlib import Path
from typing import Any

REQUEST_SCHEMA = "nalu.h3_english_contract_request.v1"
ANSWERS_SCHEMA = "nalu.h3_english_contracts.v1"
CJK = re.compile(r"[㐀-鿿]")
OPTIONAL_BEAT_FIELDS = ("contact_point", "force_feedback", "primary_feedback", "force_origin",
                        "microexpression_cue", "body_sync_cue", "internal_transition_after")
CAMERA_TEXT_FIELDS = ("start_framing", "end_framing", "follow_subject", "subject_to_keep")
SOUND_KEYS = ("ambience", "foley", "action_sound")
SPATIAL_FIELDS = ("speaker_facing_direction", "speaker_gaze_target",
                  "listener_position_relative_to_speaker", "listener_facing_direction",
                  "listener_gaze_target", "offscreen_listener_visual_cues")


def is_h3(unit: dict[str, Any]) -> bool:
    return str(unit.get("model") or "").lower() in {"minimax-h3", "h3"}


def plan_for(unit: dict[str, Any]) -> dict[str, Any]:
    try:
        from tools.video_execution_plan_compiler import compile_video_execution_plan
    except ModuleNotFoundError:
        from video_execution_plan_compiler import compile_video_execution_plan
    probe = deepcopy(unit)
    probe.pop("h3_provider_english_contract", None)
    return compile_video_execution_plan(probe)


def _camera_rows(unit: dict[str, Any], plan: dict[str, Any]) -> list[dict[str, Any]]:
    try:
        from tools.h3_provider_prompt_renderer import _shot_rows
    except ModuleNotFoundError:
        from h3_provider_prompt_renderer import _shot_rows
    action_beats = (plan.get("action_ir") or {}).get("causal_chains") or plan.get("beats") or []
    try:
        return _shot_rows(unit, plan, action_beats)
    except ValueError:
        return []


def _camera_slots(camera_plan: dict[str, Any]) -> tuple[dict[str, str], dict[str, str]]:
    source = {k: str(camera_plan[k]) for k in CAMERA_TEXT_FIELDS
              if camera_plan.get(k) and CJK.search(str(camera_plan[k])) and not camera_plan.get(f"{k}_en")}
    return source, {k: "" for k in source}


def _director_v2_slots(unit: dict[str, Any], plan: dict[str, Any] | None = None
                       ) -> tuple[dict[str, Any], dict[str, Any]] | None:
    """DIRECTOR_PROMPT_V2 units only: English appearance / wardrobe / creature look per subject and one
    setting sentence, for every such text the unit has only in Chinese.  V1 units get no slot, so their
    request (and its digest) is unchanged."""
    try:
        from tools.provider_scope_projection import is_director_prompt_v2
    except ModuleNotFoundError:
        from provider_scope_projection import is_director_prompt_v2
    if not is_director_prompt_v2(unit):
        return None
    try:
        from tools.h3_director_prompt_v2 import _source_action_texts, named_props, setting_source, subject_sources
    except ModuleNotFoundError:
        from h3_director_prompt_v2 import _source_action_texts, named_props, setting_source, subject_sources
    src_subjects: dict[str, Any] = {}
    tpl_subjects: dict[str, Any] = {}
    for row in subject_sources(unit):
        keys = ("look",) if row["kind"] == "BEING" else ("appearance", "wardrobe")
        slots = {key: row[key] for key in keys if row.get(key) and CJK.search(str(row[key]))}
        if slots:
            src_subjects[row["entity_id"]] = {"name": row.get("name") or row["entity_id"], **slots}
            tpl_subjects[row["entity_id"]] = {key: "" for key in slots}
    src: dict[str, Any] = {}
    tpl: dict[str, Any] = {}
    if src_subjects:
        src["subjects"], tpl["subjects"] = src_subjects, tpl_subjects
    setting = setting_source(unit)
    if setting and CJK.search(setting):
        src["setting"] = setting
        tpl["setting"] = ""
    # H3_PROP_NAMED_DESCRIBED (device 1101 E24): an object the action names without an English description gets one
    props = {row["key"]: row for row in named_props(unit, _source_action_texts(unit, plan)) if not row["description"]}
    if props:
        src["props"] = {key: {"name": row["name"], "declared": row["declared"]} for key, row in props.items()}
        tpl["props"] = {key: {"description": ""} for key in props}
    if not src:
        return None
    src["instructions"] = ("appearance: face, age, hair and build only; wardrobe: the clothes in words; "
                           "setting: one or two sentences that START with the scene's own location (the first item of "
                           "the source, e.g. the teahouse, the shop, the boat) and its layout; the series world is "
                           "era background only and never replaces that place (time, weather and light are stated "
                           "from other fields); props: one concrete description per object (material, size, colour, "
                           "shape), the same words for the same object in every unit of the episode")
    return src, tpl


def request_row(unit: dict[str, Any], plan: dict[str, Any] | None = None) -> dict[str, Any]:
    plan = plan or plan_for(unit)
    src: dict[str, Any] = {}
    tpl: dict[str, Any] = {}
    for key in ("identity_prop_fact", "space_weather_fact"):
        src[key] = plan.get(key) or ""
        tpl[key] = ""
    if plan.get("persistent_state_contract"):
        src["persistent_state_lock"] = plan["persistent_state_contract"]
        tpl["persistent_state_lock"] = ""
    shot_states = plan.get("shot_state_contracts") or []
    if shot_states:
        src["shot_state_locks"] = shot_states
        tpl["shot_state_locks"] = [""] * len(shot_states)
    src_beats, tpl_beats = [], []
    action_beats = (plan.get("action_ir") or {}).get("causal_chains") or plan.get("beats") or []
    for index, beat in enumerate(plan.get("beats") or []):
        rendered = action_beats[index] if index < len(action_beats) else beat
        merged = {**beat, **{k: v for k, v in rendered.items() if v}}
        s = {k: merged.get(k) for k in ("entry_state", "primary_action", "exit_state", *OPTIONAL_BEAT_FIELDS,
                                        "dialogue") if merged.get(k)}
        s["secondary_feedback"] = list(merged.get("secondary_feedback") or [])
        business = _beat_business(unit, rendered.get("source_index") or beat.get("source_index"))
        if business:
            # PERFORMANCE_VARIETY_V1 (JA-01 E08): the beat's concrete business, so the translation describes THIS
            # beat's movement instead of a placeholder ("delivers the line with a clear gesture")
            s["performance_business_en"] = business
        t = {k: "" for k in ("entry_state", "primary_action", "exit_state")}
        for key in OPTIONAL_BEAT_FIELDS:
            if merged.get(key):
                t[key] = ""
        t["secondary_feedback"] = [""] * len(beat.get("secondary_feedback") or [])
        src_beats.append(s)
        tpl_beats.append(t)
    src["beats"], tpl["beats"] = src_beats, tpl_beats
    sounds = plan.get("sounds") or {}
    src["sounds"] = {k: list(sounds.get(k) or []) for k in SOUND_KEYS}
    tpl["sounds"] = {k: [""] * len(sounds.get(k) or []) for k in SOUND_KEYS}
    env = plan.get("environment_motion") or []
    src["environment_motion"], tpl["environment_motion"] = list(env), [""] * len(env)
    transition = plan.get("transition") or {}
    src["transition"] = {k: transition[k] for k in ("incoming", "outgoing") if transition.get(k)}
    tpl["transition"] = {k: "" for k in src["transition"]}
    spatial_src, spatial_tpl = [], []
    for role in plan.get("role_bindings") or []:
        values = role.get("spatial_dialogue") or {}
        if not values:
            continue
        row_src = {"shot_id": str(role.get("shot_id") or "")}
        row_tpl = {"shot_id": ""}
        for key in SPATIAL_FIELDS:
            if values.get(key):
                row_src[key] = values[key]
                row_tpl[key] = ""
        spatial_src.append(row_src)
        spatial_tpl.append(row_tpl)
    if spatial_src:
        src["spatial_dialogue"], tpl["spatial_dialogue"] = spatial_src, spatial_tpl
    director = _director_v2_slots(unit, plan)
    if director:
        src["director_v2"], tpl["director_v2"] = director
    rows = _camera_rows(unit, plan)
    if rows:
        pairs = [_camera_slots(row.get("camera_plan") or {}) for row in rows]
        src["camera_plans"], tpl["camera_plans"] = [p[0] for p in pairs], [p[1] for p in pairs]
    else:
        src["camera_plan"], tpl["camera_plan"] = _camera_slots(plan.get("camera_plan") or {})
    return {
        "unit_id": str(unit.get("unit_id")),
        "answer_key": answer_key(unit, plan),
        "source_digest": source_digest(src, tpl),
        "execution_semantics_sha256": plan["execution_semantics_sha256"],
        "duration_seconds": plan.get("duration_seconds"),
        "source": src,
        "english": tpl,
    }


def _beat_business(unit: dict[str, Any], source_index: Any) -> str:
    try:
        position = int(source_index) - 1
    except (TypeError, ValueError):
        return ""
    specs = unit.get("ordered_prompt_specs") or []
    spec = specs[position] if 0 <= position < len(specs) and isinstance(specs[position], dict) else {}
    return str(((spec.get("action") or {}) if isinstance(spec.get("action"), dict) else {})
               .get("performance_business_en") or "").strip()


#: the part of the translator instructions that forbids placeholder acting (JA-01 E08 2026-11-22)
BEAT_TEXT_RULE = (
    "Every beat's entry_state / primary_action / exit_state / contact_point / force_feedback describes THAT beat's own "
    "visible movement and state (use the beat's performance_business_en when given); never a template repeated across "
    "beats or units, never a generic placeholder such as 'delivers the line with a clear gesture', 'visible posture "
    "change', 'gesture settles', and never a raised or pointing index finger unless the source itself says pointing. "
    "All units of one scene describe the same place in space_weather_fact (the scene's location, not a new one per "
    "shot). "
    "Name only people who are in this unit's visible cast: a person the source mentions who is not in this shot is "
    "never named in entry_state / primary_action / exit_state -- describe only what the visible people do (e.g. "
    "'holds her dagger level, its point toward frame left'), so the video model invents no extra person or hand; "
    "who acts and who holds an object stays exactly as the source says. ")


#: BILI_V1 series only (CHANGE_SPEC WP4): appended to the request instructions; LEGACY requests are unchanged
BILI_V1_RULE = (" BILI_V1: translate literally; keep the object, the hand, the verb; no paraphrase into mood words.")


def source_digest(source: dict[str, Any], template: dict[str, Any]) -> str:
    """Digest of the text to translate and the answer shape.  Two plans of one unit can differ only in
    metadata (e.g. a rolling wave's event-boundary decision); then the translation is reused."""
    import hashlib
    return hashlib.sha256(json.dumps([source, template], ensure_ascii=False, sort_keys=True).encode("utf-8")).hexdigest()


def answer_key(unit: dict[str, Any], plan: dict[str, Any]) -> str:
    return f"{unit.get('unit_id')}@{str(plan['execution_semantics_sha256'])[:16]}"


def english_problems(english: dict[str, Any], template: dict[str, Any], path: str = "english") -> list[str]:
    """Shape and language check of an answer against the request template (empty list == usable)."""
    problems: list[str] = []
    if isinstance(template, dict):
        if not isinstance(english, dict):
            return [f"{path}:NOT_AN_OBJECT"]
        for key, sub in template.items():
            if key not in english:
                problems.append(f"{path}.{key}:MISSING")
            else:
                problems.extend(english_problems(english[key], sub, f"{path}.{key}"))
    elif isinstance(template, list):
        if not isinstance(english, list) or len(english) != len(template):
            return [f"{path}:COUNT:{len(english) if isinstance(english, list) else 'n/a'}!={len(template)}"]
        for index, (value, sub) in enumerate(zip(english, template)):
            problems.extend(english_problems(value, sub, f"{path}[{index}]"))
    else:
        text = str(english or "").strip()
        if not text:
            problems.append(f"{path}:EMPTY")
        elif CJK.search(text):
            problems.append(f"{path}:CHINESE_TEXT")
    return problems


def apply_answers(unit: dict[str, Any], answers: dict[str, Any]) -> dict[str, Any] | None:
    """Bind the unit's answer if it matches the current plan; else return the request row."""
    plan = plan_for(unit)
    row = request_row(unit, plan)
    rows = (answers or {}).get("units") or {}
    answer = rows.get(row["answer_key"]) or rows.get(str(unit.get("unit_id"))) or {}
    if answer.get("source_digest") and answer.get("source_digest") != row["source_digest"]:
        # H3_ENGLISH_SOURCE_DIGEST_BOUND_V1 (ROAN job_da7519b5 E01 v2, 2026-12-25): the lead was recast -- her looks and
        # wardrobe changed in the source while the plan's execution semantics did not, and the old English (the old
        # jacket and top) was bound on the key alone.  A recorded translation of different source text is stale.
        answer = {"english": answer.get("english")}
    if not answer.get("english") or answer.get("execution_semantics_sha256") != plan["execution_semantics_sha256"]:
        # same source text, different plan metadata: reuse that translation for this plan
        reuse = next((r for k, r in rows.items() if (k == str(unit.get("unit_id")) or k.startswith(f"{unit.get('unit_id')}@"))
                      and r.get("source_digest") == row["source_digest"] and r.get("english")), None)
        if reuse:
            answer = {"execution_semantics_sha256": plan["execution_semantics_sha256"], "english": reuse["english"]}
    english = answer.get("english")
    if answer.get("execution_semantics_sha256") != plan["execution_semantics_sha256"] or not english:
        uid = str(unit.get("unit_id"))
        older = english or any(key == uid or key.startswith(uid + "@") for key in rows)
        row["reason"] = "STALE_SOURCE_CHANGED" if older else "MISSING"
        return row
    problems = english_problems(english, row["english"]) or _frame_name_problems(unit, plan, english)
    if problems:
        row["reason"] = "ANSWER_INVALID"
        row["problems"] = problems[:20]
        row["previous_english"] = english
        return row
    contract = deepcopy(english)
    contract["schema"] = "qingshan.h3_provider_english_contract.v1_source_sha_bound"
    contract["source_execution_semantics_sha256"] = plan["execution_semantics_sha256"]
    unit["h3_provider_english_contract"] = contract
    return None


def _frame_name_problems(unit: dict[str, Any], plan: dict[str, Any], english: dict[str, Any]) -> list[str]:
    """DIRECTOR_PROMPT_V2 only: names of people the English action text names although the unit does not show them
    (h3_director_prompt_v2.people_named_outside_frame) -- the writer rewrites them (H3_ACTION_NAMES_ONLY_FRAME)."""
    try:
        from tools.provider_scope_projection import is_director_prompt_v2
        from tools.h3_director_prompt_v2 import english_action_texts, people_named_outside_frame
    except ModuleNotFoundError:
        from provider_scope_projection import is_director_prompt_v2
        from h3_director_prompt_v2 import english_action_texts, people_named_outside_frame
    if not is_director_prompt_v2(unit) or not isinstance(english, dict):
        return []
    return [f"english.beats:NAMES_PERSON_NOT_IN_FRAME:{name}:rewrite without naming {name}; describe only what the "
            "visible people do" for name in people_named_outside_frame(unit, plan, english_action_texts(english))]


def bind_or_request(units: list[dict[str, Any]], answers_path: Path) -> list[dict[str, Any]]:
    """Bind every H3 unit it can; write ``<answers>.REQUEST.json`` for the rest and return them."""
    try:
        answers = json.loads(answers_path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        answers = {}
    pending = [row for row in (apply_answers(unit, answers) for unit in units if is_h3(unit)) if row]
    request_path = answers_path.with_name(answers_path.stem + ".REQUEST.json")
    if pending:
        request_path.parent.mkdir(parents=True, exist_ok=True)
        request_path.write_text(json.dumps({
            "schema": REQUEST_SCHEMA,
            "answers_file": str(answers_path),
            "answers_schema": ANSWERS_SCHEMA,
            "instructions": (
                "For every unit below, fill `english` (same shape, every string non-empty, no Chinese "
                "characters) as a faithful English rendering of `source`: concrete visible states, actions, "
                "framings and sounds; character names spelled exactly as the `english` template and the identity "
                "references write them (never a new spelling, a pinyin form or a job title); never add or "
                "drop an event. Dialogue stays out of these fields (it is rendered verbatim in Chinese). "
                + BEAT_TEXT_RULE +
                "Write the answers file as {\"schema\": answers_schema, \"units\": {<answer_key>: "
                "{\"execution_semantics_sha256\": <copied>, \"source_digest\": <copied>, \"english\": {...}}}} — keep "
                "every existing entry, add one per requested answer_key — then re-run the same stage."
                + (BILI_V1_RULE if any(str(u.get("craft_profile") or "").upper() == "BILI_V1" for u in units) else "")),
            "units": pending,
        }, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    elif request_path.is_file():
        request_path.unlink()
    return pending
