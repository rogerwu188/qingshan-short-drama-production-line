"""MiniMax-H3 prompts written by a model (H3_SIX_SECTION_V1, owner 2026-12-15).

The compiled prompt is a correct list of rules, and H3 films it badly: 0 of 7 usable on four hard shots, against 5 of 7
when a model wrote MiniMax's own six sections from the same facts while looking at the same pictures, and a second
model that had not seen the writer's reasoning read the result (H3官方六段式测试/结论.md).  This module does that at the
last step before the POST:

* ``facts(task)`` -- what the compile knows about the unit, without the rule text: shots and cut times, who is on
  screen, wardrobe now, props and holders, place, exact lines, references, how the previous unit ended, the
  corrections a redo carries.
* ``write(...)`` -- writer -> reader -> writer (at most ``MAX_ROUNDS``), then it goes.  The reader sees the prompt and
  its pictures only.
* ``check(...)`` -- code judges only what must be exact: dialogue, reference numbers, cut times, length.
* ``prepare(task, compiled)`` -- the submitter's one entry: the text and references to send, or None for the compiled
  prompt.  It never raises and never blocks; every failure means "send the compiled prompt".

The compiled prompt stays the task's prompt: fingerprints, receipts, reviews and redo bindings are unchanged, and the
result is stored per unit keyed by the compiled text and reference shas, so a re-entry is free and a redo (whose
compiled text carries its correction) is a new write that folds the correction in.

Switch: ``qingshan.json`` ``generation.h3_prompt_writer`` = ``off`` | ``auto`` | ``gpt-6.1-sol`` | ``claude-opus-5-5``
(env ``NALU_H3_PROMPT_WRITER`` wins); a config without the key is off, so a running series does not change.

* ``auto`` is what a NEW series starts with (``configs/pipeline.example.json``): gpt-6.1-sol for every clip except the
  fight clips (``fight_clip``), which are planned and sent as they are with the writer off.  An episode whose clips were
  planned before ``auto`` was set stays as it was to its end.
* a model name is an explicit choice and means every clip, fights included, from the next clip sent.

An episode that was planned before the switch was turned on keeps its plan (``episode_planning``).
"""
from __future__ import annotations

import base64
import hashlib
import io
import json
import os
import re
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any, Callable

try:
    from tools import steady_take as _take
except ModuleNotFoundError:  # pragma: no cover - flat engine tools/ on sys.path
    import steady_take as _take  # type: ignore

ROOT = Path(__file__).resolve().parents[1]
VERSION = "H3_SIX_SECTION_V1"
CONFIG_KEY = "h3_prompt_writer"
READER_KEY = "h3_prompt_reader"
CAP_KEY = "h3_prompt_writer_credit_cap"
ENV = "NALU_H3_PROMPT_WRITER"
SOL, SOL_READER, OPUS = "gpt-6.1-sol", "gpt-6.2-sol", "claude-opus-5-5"
WRITERS = (SOL, OPUS)
AUTO = "auto"
ALIASES = {"opus": OPUS, "claude": OPUS, "sol": SOL, "gpt": SOL}
#: the reader is never the writer's own model
DEFAULT_READER = {SOL: SOL_READER, OPUS: SOL}
DEFAULT_CAP = {SOL: 25.0, OPUS: 110.0}
MAX_ROUNDS = 2
UNIT_DEADLINE_S = 900.0
CALL_TIMEOUT_S = 300.0
STILL_LIMIT_S = 1.2
RUNE_LIMIT = 10_000
CUT_TOLERANCE_S = 0.35
PREWRITE_WORKERS = 4
IMAGE_LONG_SIDE = 1152
SECTIONS = ("subject_definitions", "summary", "retention_analysis", "detailed_description", "overall_soundscape",
            "non_diegetic_music")
LANG_TAG = {"zh": "Chinese", "en": "English", "ja": "Japanese", "ko": "Korean", "es": "Spanish"}
GUIDE_DIR = ROOT / "assets" / "h3_official"
TAIL_ROLES = {"PREVIOUS_UNIT_REAL_FINAL_FRAME", "PREVIOUS_UNIT_FINAL_FRAME"}
#: never a picture for H3: floor plans, and the previous unit's frame sent only as a state reference
DIAGRAM = re.compile(r"space_map|SPACE_MAP|GSM-|subspace|SUBSPACE|overview", re.I)
PLACE_ROLES = {"SCENE_LOCATION_REFERENCE", "SCENE_ANGLE_PLATE"}
STATE_ONLY_ROLES = {"PREVIOUS_REAL_TAIL_STATE_AUTHORITY"}
_D = re.compile(r"<d>\s*(\[[A-Za-z ]+\])?\s*(.*?)\s*</d>", re.S)
_CUT = re.compile(r"\[Shot (\d+)\]\s*At (\d{2}):(\d{2}\.\d{1,3})")
_MACHINE = re.compile(r"\b(?:CHAR|LOC|PROP|SUBSPACE|ZONE|ANGLE|AXIS|GSM)-[A-Z0-9-]+|\bE\d{2}-(?:S\d|VU)")
_CJK = re.compile(r"[㐀-鿿぀-ヿ가-힯]")
_LOCK = threading.Lock()


# ------------------------------------------------------------------------------------------------ switch
def _config(environ: Any = None) -> dict[str, Any]:
    env = os.environ if environ is None else environ
    path = env.get("QINGSHAN_CONFIG") or (Path(env["NALU_RUNTIME_ROOT"]) / "qingshan.json"
                                          if env.get("NALU_RUNTIME_ROOT") else None)
    if not path:
        return {}
    try:
        return dict((json.loads(Path(path).read_text(encoding="utf-8")) or {}).get("generation") or {})
    except (OSError, ValueError, AttributeError, TypeError):
        return {}


def _setting(environ: Any = None) -> str:
    env = os.environ if environ is None else environ
    return str(env.get(ENV) or _config(env).get(CONFIG_KEY) or "").strip().lower()


def writer(environ: Any = None) -> str:
    """The configured writer model, '' when off (the default, and any unknown value)."""
    value = _setting(environ)
    value = SOL if value == AUTO else ALIASES.get(value, value)
    return value if value in WRITERS else ""


def episode_writer(episode: str) -> str:
    """:func:`writer` for this episode: under ``auto`` '' when its clips were planned without the writer."""
    model = writer()
    return "" if model and _setting() == AUTO and not episode_planning(episode) else model


def fight_clip(task: dict[str, Any]) -> bool:
    """A clip of fight moves: the planner's own mark, or (a LINE_UNIT episode has none) the same test on its shots."""
    chunk = _machine(task, "scene_chunk")
    if chunk:
        return bool(chunk.get("movement_exchange"))
    try:
        from tools import h3_scene_chunk as _hc  # noqa: PLC0415
    except ModuleNotFoundError:  # pragma: no cover - flat sys.path deployments
        import h3_scene_chunk as _hc  # type: ignore  # noqa: PLC0415
    return any(_hc.is_fight_shot({"prompt_spec": s}) for s in _machine(task, "ordered_prompt_specs") or []
               if isinstance(s, dict))


def reader_for(model: str, environ: Any = None) -> str:
    env = os.environ if environ is None else environ
    value = str(env.get("NALU_H3_PROMPT_READER") or _config(env).get(READER_KEY) or "").strip().lower()
    value = ALIASES.get(value, value)
    return value if value in (SOL, SOL_READER, OPUS) and value != model else DEFAULT_READER[model]


def _planning_lock(episode: str, env: Any) -> Path:
    return Path(env["NALU_RUNTIME_ROOT"]) / "preproduction" / episode / "h3_six_section_planning.json"


def fights_planned(episode: str) -> bool:
    """Whether the episode's fight clips are planned for the writer too (two actions each); decided with the plan."""
    if os.environ.get("NALU_RUNTIME_ROOT") and episode:
        try:
            return bool(json.loads(_planning_lock(episode, os.environ).read_text(encoding="utf-8")).get("fights", True))
        except (OSError, ValueError, AttributeError):
            pass
    return _setting() != AUTO


def episode_planning(episode: str, *, environ: Any = None) -> bool:
    """Whether this episode's units are PLANNED for the six-section path (start frame per new angle, two actions per
    fight clip).  Decided once: an episode that already has a grouping plan when the switch is first seen keeps the
    plan it has, so turning the switch on mid-episode never re-cuts units that are paid for."""
    env = os.environ if environ is None else environ
    if not writer(env) or not env.get("NALU_RUNTIME_ROOT") or not episode:
        return bool(writer(env)) and not env.get("NALU_RUNTIME_ROOT")
    lock = _planning_lock(episode, env)
    try:
        if lock.is_file():
            return bool(json.loads(lock.read_text(encoding="utf-8")).get("planned"))
        work = Path(env.get("NALU_WORK_ROOT") or ROOT / "workflow" / "nalu")
        started = (work / episode / "preproduction" / f"{episode}_VIDEO_UNIT_GROUPING_PLAN_V1.json").is_file()
        lock.parent.mkdir(parents=True, exist_ok=True)
        lock.write_text(json.dumps({"schema": "nalu.h3_six_section_planning.v1", "planned": not started,
                                    "writer": writer(env), "fights": _setting(env) != AUTO}) + "\n", encoding="utf-8")
        return not started
    except (OSError, ValueError):
        return False


# ------------------------------------------------------------------------------------------------ planning rules
def same_view(previous: dict[str, Any] | None, current: dict[str, Any] | None) -> bool:
    """The current shot goes on in the previous shot's picture: same camera side and size, same people seen the same
    way.  Only then may a unit open on the previous unit's last frame; every other boundary is a cut and gets a start
    frame drawn for its own angle."""
    def view(shot: dict[str, Any] | None) -> tuple[Any, ...]:
        spec = (shot or {}).get("prompt_spec") if isinstance((shot or {}).get("prompt_spec"), dict) else (shot or {})
        cam = spec.get("camera_plan") if isinstance(spec.get("camera_plan"), dict) else {}
        cast = frozenset((str(r.get("character_id") or ""), str(r.get("face_visibility") or ""))
                         for r in spec.get("cast") or [] if isinstance(r, dict)
                         and r.get("face_visibility") != "OFFSCREEN_VOICE_ONLY")
        return cast, str(cam.get("shot_scale") or ""), str(cam.get("camera_side") or ""), str(cam.get("camera_height") or "")
    return bool(previous) and bool(current) and view(previous) == view(current)


# ------------------------------------------------------------------------------------------------ facts
def _en(value: Any) -> str:
    return re.sub(r"\s+", " ", str(value or "")).strip()


def _compact(value: Any) -> Any:
    """Without empty members."""
    if isinstance(value, dict):
        out = {k: _compact(v) for k, v in value.items()}
        return {k: v for k, v in out.items() if v not in ("", None, [], {}, "-")}
    if isinstance(value, list):
        return [v for v in (_compact(x) for x in value) if v not in ("", None, [], {})]
    return value


def _machine(task: dict[str, Any], key: str) -> Any:
    return (task.get("machine_contract") or {}).get(key) or task.get(key)


def expected_lines(compiled: str) -> list[tuple[str, str]]:
    """[(language tag, exact words)] in order -- the compiled prompt's own dialogue literals."""
    return [((tag or "").strip("[]"), words) for tag, words in _D.findall(compiled)]


def cut_times(task: dict[str, Any], compiled: str) -> list[float]:
    """The cut times the rest of the episode relies on (shots 2..n)."""
    chunk = _machine(task, "scene_chunk") or {}
    if chunk.get("movement_exchange"):
        return []
    found = [int(m) * 60 + float(s) for _n, m, s in _CUT.findall(compiled)]
    if found:
        return found
    held = chunk.get("held") or []  # STEADY_TAKE_V1: no cut where the picture goes on
    return [float(x) for i, x in enumerate(chunk.get("starts") or []) if i and not (i < len(held) and held[i])]


def _place_side(task: dict[str, Any]) -> str:
    """The camera side (MASTER / SIDE / ... / REVERSE) a later shot of the clip turns to, '' when it keeps the first
    one.  It picks WHICH picture of the place goes along; one always does, as background only: without it H3 invented
    another room, with two or a "shot" reading of it close-ups came back wide (ROAN 0430 E01, 2026-12-16)."""
    specs = [s for s in _machine(task, "ordered_prompt_specs") or [] if isinstance(s, dict)]
    chunk = _machine(task, "scene_chunk") or {}
    if len(specs) < 2 or chunk.get("movement_exchange"):
        return ""
    angles = [str(a or "").upper() for a in chunk.get("angles") or []]
    for angle in angles[1:]:
        if angle != angles[0]:
            return angle
    def faced(spec: dict[str, Any]) -> set[str]:
        return {str(r.get("character_id")) for r in spec.get("cast") or [] if r.get("face_visibility") == "FRONT_FACE_VISIBLE"}
    first = faced(specs[0])
    if first and any(faced(s) and not faced(s) & first for s in specs[1:]):  # a reverse shot
        return "REVERSE"
    return ""


def references(task: dict[str, Any]) -> list[dict[str, Any]]:
    """The pictures to send, in order: the start frame, then one picture per person / prop / place.  Floor plans, a
    previous frame sent only as a state reference, and a second sheet of the same person are left out."""
    paths, roles = list(task.get("reference_images") or []), list(task.get("reference_roles") or [])
    shas = list(task.get("reference_sha256") or [])
    ids = {str(r.get("path") or ""): str(r.get("entity_id") or "") for r in task.get("reference_image_sequence") or []}
    bound = {int(r["reference_index"]): str(r.get("entity_id") or "")
             for r in (task.get("provider_scope_projection") or {}).get("reference_identity_bindings") or []
             if r.get("reference_index") is not None}
    acts = json.dumps([((s.get("action") or {}).get("primary_action"), (s.get("action") or {}).get("completion_state"))
                       for s in _machine(task, "ordered_prompt_specs") or []], ensure_ascii=False)
    unmasks = bool(re.search(r"(?:摘|揭|取|脱|掀)[^，。；]{0,6}(?:面具|面罩|鬼面)|(?:takes? off|removes?|lifts?) (?:the|his|her) mask", acts))
    side = _place_side(task)
    places = [i for i, role in enumerate(roles, 1) if i > 1 and role in PLACE_ROLES and i <= len(paths)
              and not DIAGRAM.search(str(paths[i - 1]).rsplit("/workflow/", 1)[-1])]
    named = [i for i in places if side and f"_ANGLE_{side}." in str(paths[i - 1])]
    still = [i for i in places if roles[i - 1] == "SCENE_LOCATION_REFERENCE"]
    place = (named or still or places)[:1]
    out: list[dict[str, Any]] = []
    seen: set[str] = set()
    for i, path in enumerate(paths, 1):
        role = str(roles[i - 1]) if i <= len(roles) else ""
        entity = bound.get(i) or ids.get(str(path), "")
        if i > 1:
            if role in STATE_ONLY_ROLES or role in TAIL_ROLES or DIAGRAM.search(str(path).rsplit("/workflow/", 1)[-1]):
                continue
            if i in places and i not in place:
                continue
            if entity.startswith("CHAR-") and entity in seen and not unmasks:
                continue
            seen.add(entity)
        out.append({"path": str(path), "role": role, "entity_id": entity if i > 1 else "",
                    "sha256": shas[i - 1] if i <= len(shas) else "", "source_index": i})
    return out


def _plain(value: Any) -> str:
    """English text, or '' when any of it is not."""
    return "" if _CJK.search(str(value or "")) else _en(value)


def _own_look(entity: dict[str, Any]) -> tuple[str, str]:
    """(looks, outfit) the contract itself states in English: an English series needs no translation, so the translated
    contract has no subjects and the writer was told neither (ROAN "Everyday finds" E02, 2026-12-16)."""
    garments = entity.get("wardrobe_garments") if isinstance(entity.get("wardrobe_garments"), dict) else {}
    outfit = "; ".join(dict.fromkeys(_plain(v).rstrip(".;") for v in garments.values() if isinstance(v, str) and _plain(v)))
    return _plain(entity.get("appearance_ch1") or entity.get("appearance")), outfit


def _shot_facts(spec: dict[str, Any], beat: dict[str, Any], names: dict[str, str]) -> dict[str, Any]:
    action = spec.get("action") or {}
    perf = action.get("performance") or {}
    acted = perf.get("authored_en") or perf.get("authored") or {}
    cont = spec.get("continuity") or {}
    cam = spec.get("camera_plan") or {}
    sees = {"FRONT_FACE_VISIBLE": "face to camera side", "BACK_AND_SHOULDERS_ONLY": "from behind, back and shoulder only"}
    moved = [{"prop": _en(r.get("name_en") or r.get("what_en")), "from": _holder(r.get("start"), names),
              "to": _holder(r.get("end"), names)}
             for r in (cont.get("props") or []) + (cont.get("held") or []) if isinstance(r, dict)
             and (r.get("start") or {}) != (r.get("end") or {})
             # OFF_FRAME_MOVE (ROAN "Everyday finds" E02, 2026-12-16): Jo picks the plates up while the frame is Len's hand
             and (str((r.get("end") or {}).get("holder") or (r.get("start") or {}).get("holder") or "")
                  in {"", *(str(c.get("character_id")) for c in spec.get("cast") or [])})]
    return {
        "framing": {"size": _en(cam.get("shot_scale")).replace("_", " ").lower(),
                    "camera": " ".join(x for x in (_en(cam.get("motion_family")).replace("_", " ").lower(),
                                                   _en(cam.get("motion_direction")).replace("NONE", "").lower()) if x),
                    "height": _en(cam.get("camera_height")).replace("_", " ").lower(),
                    # an English series' compiler framing is half Chinese and names a set piece by rota ("Len在Birch Lane
                    # kitchenclosed front room door beside the dresser旁"): it says nothing the facts do not
                    "opens_as": _plain(cam.get("start_framing")), "ends_as": _plain(cam.get("end_framing"))
                    if cam.get("end_framing") != cam.get("start_framing") else ""},
        "on_screen": [names.get(str(r.get("character_id")), _en(r.get("character"))) + " ("
                      + sees.get(str(r.get("face_visibility")), _en(r.get("face_visibility")).lower().replace("_", " ")) + ")"
                      for r in spec.get("cast") or [] if r.get("face_visibility") != "OFFSCREEN_VOICE_ONLY"],
        "at_start": _en(beat.get("entry_state") or action.get("start_state")),
        "action": _en(beat.get("primary_action") or action.get("primary_action")),
        "script_action": _en(action.get("primary_action")) if _CJK.search(str(action.get("primary_action") or "")) else "",
        "at_end": _en(beat.get("exit_state") or action.get("completion_state")),
        "contact": _en(action.get("contact_point")),
        "acting": {"does": _en(acted.get("visible")), "shows": _en(acted.get("leak")), "ends": _en(acted.get("end")),
                   "delivery": _unquoted(perf.get("delivery_en") or perf.get("delivery"))},
        "listener": _en(action.get("listener_reaction_en")),
        "who_is_on_which_side": _take.side_words(spec, [str(r.get("character_id")) for r in spec.get("cast") or []
                                                        if r.get("face_visibility") != "OFFSCREEN_VOICE_ONLY"], names),
        "props_that_move": moved,
    }


def _positions(spec: dict[str, Any], before: list[dict[str, Any]], names: dict[str, str], hidden: set[str]) -> list[str]:
    """Where the people of a later shot are, when the opening state does not say it (Everyday finds E02 VU-008,
    2026-12-17: Len stands at the table behind Jo; nobody said so, and the writer explained that the first picture does
    not show him by seating him, between two clips in which he stands)."""
    def where(row: dict[str, Any], cid: str) -> str:
        return _en((((row.get("continuity") or {}).get("people") or {}).get(cid) or {}).get("where_en"))
    out = []
    for cast in spec.get("cast") or []:
        cid = str(cast.get("character_id"))
        place = where(spec, cid)
        known = [where(b, cid) for b in before if cid in {str(c.get("character_id")) for c in b.get("cast") or []}]
        if not place or cast.get("face_visibility") == "OFFSCREEN_VOICE_ONLY" or (known and known[-1] == place):
            continue
        parts = [x for x in place.split(", ") if not any(re.search(rf"\b{re.escape(h)}\b", x, re.I) for h in hidden)]
        if parts:
            out.append(f"{names.get(cid, _en(cast.get('character')))} is {', '.join(parts)}")
    return out


def _unquoted(text: Any) -> str:
    """A delivery note without the words it quotes from the line ('landing the stress on "money"'): H3 spoke such notes
    aloud after the line (0430, 2026-12-16)."""
    return re.sub(r"[\"\u201c\u300c\u2018][^\"\u201d\u300d\u2019]{1,40}[\"\u201d\u300d\u2019]", "the key word", _en(text))


def _without_line_words(note: str, lines: list[tuple[str, str]]) -> str:
    """The delivery note without words of the line named outside quotes ("brightness on good chair, then remember
    falls"; 0430 E01 VU-011): runs of the line's words that hold one of four letters or more become "the words"."""
    tokens = {w for _tag, words in lines for w in re.findall(r"[a-z']+", words.lower())}
    def swap(match: Any) -> str:
        return "the words" if any(len(w) >= 4 for w in re.findall(r"[a-z']+", match.group(0).lower())) else match.group(0)
    if not note or not any(len(w) >= 4 for w in tokens):
        return note
    word = "(?:" + "|".join(sorted((re.escape(w) for w in tokens), key=len, reverse=True)) + ")"
    return re.sub(rf"\b{word}\b(?: {word}\b)*", swap, note, flags=re.I)


def spoken_in_direction(text: str, lines: list[tuple[str, str]]) -> list[str]:
    """Words of a line that the prompt repeats outside its <d>: three in a row, or any of them in quotes."""
    outside = _D.sub(" | ", text)
    flat = " ".join(re.findall(r"[\w']+", outside.lower()))
    quoted = [set(re.findall(r"[\w']+", q.lower())) for q in re.findall(r"[\"\u201c]([^\"\u201d\n]{1,80})[\"\u201d]", outside)]
    found: list[str] = []
    for _tag, words in lines:
        tokens = re.findall(r"[\w']+", words.lower())
        found += [" ".join(tokens[i:i + 3]) for i in range(len(tokens) - 2) if f" {' '.join(tokens[i:i + 3])} " in f" {flat} "][:2]
        found += [" ".join(sorted(q & set(tokens))) for q in quoted if q and q <= set(tokens)]
    return list(dict.fromkeys(found))


def _holder(state: Any, names: dict[str, str]) -> str:
    state = state if isinstance(state, dict) else {}
    if state.get("holder"):
        who = names.get(str(state["holder"]), str(state["holder"]).replace("CHAR-", "").title())
        hand = _en(state.get("hand"))
        return f"{who}'s {'both hands' if hand == 'both' else hand + ' hand' if hand else 'hand'}"
    return _en(state.get("place_en") or state.get("place")).rstrip(".")


def facts(task: dict[str, Any], compiled: str, refs: list[dict[str, Any]]) -> dict[str, Any]:
    """What the compile knows about the unit, in plain data."""
    specs = [s for s in _machine(task, "ordered_prompt_specs") or [] if isinstance(s, dict)]
    english = _machine(task, "h3_provider_english_contract") or {}
    beats = english.get("beats") or []
    chunk = _machine(task, "scene_chunk") or {}
    v2 = english.get("director_v2") if isinstance(english.get("director_v2"), dict) else {}
    entities = {str(r.get("character_id")): r for r in _machine(task, "character_entities") or [] if isinstance(r, dict)}
    names = {cid: _en(r.get("english_name")) or _en(r.get("canonical_name")) for cid, r in entities.items()}
    visible = {str(r.get("character_id")) for s in specs for r in s.get("cast") or []}
    voices = (_machine(task, "speaker_voice_contract") or {}).get("bindings") or []
    cuts = [0.0, *cut_times(task, compiled)]
    duration = float(task.get("duration_seconds") or 0)
    fight = bool(chunk.get("movement_exchange") or task.get("combat_or_chase") or task.get("fight_or_chase"))
    single = len(cuts) == 1
    held = [bool(h) for h in chunk.get("held") or []]
    begins = [float(x) for x in chunk.get("starts") or []]
    shots = []
    hidden = {re.sub(r"^the ", "", n, flags=re.I) for cid, n in names.items() if n and cid not in visible}
    for i, spec in enumerate(specs):
        row = _shot_facts(spec, beats[i] if i < len(beats) else {}, names)
        if i and not fight:
            row["where_people_are"] = _positions(spec, specs[:i], names, hidden)
        row["acting"]["delivery"] = _without_line_words(row["acting"]["delivery"], expected_lines(compiled))
        if any(held) and len(held) == len(specs) == len(begins):
            number = i + 1 - sum(held[:i + 1])
            row = {"shot": number, "from_s": begins[i], "to_s": begins[i + 1] if i + 1 < len(begins) else duration,
                   **({"same_shot_goes_on": "no cut: same camera side, same size, same people as just before"}
                      if held[i] else {}), **row}
        elif single and len(specs) > 1:
            row = {"action_number": i + 1, **row}
        else:
            at = cuts[i] if i < len(cuts) else None
            end = cuts[i + 1] if i + 1 < len(cuts) else duration
            row = {"shot": i + 1, "from_s": at, "to_s": end, **row}
        shots.append(row)
    first = (specs[0].get("continuity") or {}) if specs else {}
    start_en = [x for x in (((first.get("state") or {}).get("start_en")) or []) if _en(x)]
    props: dict[str, str] = {}
    for s in specs:
        for r in ((s.get("continuity") or {}).get("props") or []) + ((s.get("continuity") or {}).get("held") or []):
            if isinstance(r, dict) and r.get("prop_id"):
                holder = str((r.get("start") or {}).get("holder") or "")
                if holder and holder not in visible:
                    continue
                props.setdefault(str(r["prop_id"]), _en(r.get("what_en") or r.get("name_en"))
                                 + ((" -- at the opening: " + _holder(r.get("start"), names)) if r.get("start") else ""))
    shown_names = {names.get(c, "") for c in visible}
    other = {n for n in names.values() if n} - shown_names
    start_en = [re.sub(r",? (?:eyes on [^,]+, )?not looking at the camera", lambda m: m.group(0).split(", not ")[0] if "eyes" in m.group(0) else "", x)
                for x in start_en if not x.lower().startswith("nothing at all is")]
    start_en = [x for x in start_en if not any(re.search(rf"\b{re.escape(n)}\b", x) for n in other)]
    scene = (specs[0].get("scene_state") or {}) if specs else {}
    lines = expected_lines(compiled)
    spoken = [{"speaker": names.get(str(r.get("speaker_id")), ""), "shot": _shot_of(chunk, str(r.get("shot_id")))}
              for r in chunk.get("lines") or []]
    for r in spoken:
        if r["shot"] and any(held):
            r["shot"] -= sum(held[:r["shot"]])
    if len(spoken) != len(lines):
        talk = [names.get(str((s.get("role_semantic_disambiguation") or {}).get("dialogue_speaker_id") or ""), "")
                for s in specs if _en(s.get("dialogue"))]
        spoken = [{"speaker": talk[i] if i < len(talk) else ""} for i in range(len(lines))]
    style = re.search(r"The target video is[^\n]*?(?=\.\s|;|\n|$)", compiled)
    tail = bool(refs) and refs[0]["role"] in TAIL_ROLES
    kind = {"CHARACTER_IDENTITY_REFERENCE": "identity reference of", "PROP_REFERENCE": "reference of the prop",
            "SCENE_LOCATION_REFERENCE": "the empty place, for what stands behind people after a cut; its wide view is not a shot of this clip",
            "SCENE_ANGLE_PLATE": "the empty place from another side, for what stands behind people after a cut; its wide view is not a shot of this clip"}
    prop_names = {str(r.get("prop_id")): _en(r.get("name_en") or r.get("what_en")) for s in specs
                  for r in ((s.get("continuity") or {}).get("props") or []) + ((s.get("continuity") or {}).get("held") or [])
                  if isinstance(r, dict)}
    pictures = []
    for n, r in enumerate(refs, 1):
        if n == 1:
            what = "the first frame of the video" + (" (the real last frame of the previous clip: the action simply goes on)"
                                                     if tail else " (drawn for this shot's own angle)")
        else:
            what = " ".join(x for x in (kind.get(r["role"], r["role"].lower().replace("_", " ")),
                                        names.get(r["entity_id"]) or prop_names.get(r["entity_id"], "")) if x)
        pictures.append({"label": f"<Picture {n}>", "is": what})
    out = {
        "duration_seconds": duration, "frame": str(task.get("aspect_ratio") or "9:16"),
        "style": _en(style.group(0)) if style else "", "kind": "fight or chase, one continuous shot" if fight and single
        else "fight or chase" if fight else "drama",
        "cut_times": [_stamp(c) for c in cuts[1:]],
        "pictures": pictures,
        "voices": [{"label": f"<Audio {_slot(b, n)}>", "speaker": names.get(str(b.get("character_id")), _en(b.get("speaker"))),
                    "voice": _voice(entities.get(str(b.get("character_id"))) or {}),
                    "accent": _accent(task, str(b.get("character_id") or "")),
                    **({"off_screen": True} if b.get("offscreen_voice") else {})} for n, b in enumerate(voices, 1)]
        if lines else [],
        "voices_must_not_mix": _alike_voices(voices, entities, names) if lines else "",
        "people": [{"name": names.get(cid), "sex": {"男": "male", "女": "female"}.get(_en(entities[cid].get("gender")), _en(entities[cid].get("gender"))),
                    "age": _en(entities[cid].get("apparent_age_range")),
                    "looks": _en(((v2.get("subjects") or {}).get(cid) or {}).get("appearance")) or _own_look(entities[cid])[0],
                    "wears_now": _wardrobe_now(task, cid, ((v2.get("subjects") or {}).get(cid) or {}).get("wardrobe")
                                               or _own_look(entities[cid])[1])}
                   for cid in entities if cid in visible],
        "place": {"description": _MACHINE.sub("the place", _en(v2.get("setting") or (specs[0].get("space") or {}).get("location_en") if specs else "")),
                  "time_weather_light": _MACHINE.sub("the place", re.sub(r",? within (?:SUBSPACE[-A-Z0-9 /]+)", "", _en(english.get("space_weather_fact")))),
                  "light": _en(scene.get("lighting"))},
        "opening_state": start_en, "props": list(props.values()), "shots": shots,
        "dialogue": [{**spoken[i], "write_exactly": f"<d>[{tag or LANG_TAG.get(str(task.get('dialogue_language') or 'zh'), 'Chinese')}] {words}</d>"}
                     for i, (tag, words) in enumerate(lines)],
        "seen_on_the_real_first_frame": chunk.get("start_frame_notes_en") or [],
        "carried_marks": first.get("marks_en") or [],
        "sounds": [_en(x) for x in ((english.get("sounds") or {}).get("ambience") or [] if isinstance(english.get("sounds"), dict) else [])][:3],
        "music": "none; write N/A",
        "corrections_from_the_last_take": corrections(task),
    }
    if fight:
        for row in shots:  # the shot list's "locked" is a drama default; a fight needs a camera that goes with it
            if row["framing"].get("camera") in ("locked", "static"):
                row["framing"]["camera"] = "free: let it travel with the fighters"
    if fight and len(specs) > 2:
        out["note"] = "More than two physical actions are listed. Film the two that carry the story and end on their result."
    return _compact(out)


def _shot_of(chunk: dict[str, Any], shot_id: str) -> int | None:
    ids = [str(x) for x in chunk.get("shot_ids") or []]
    return ids.index(shot_id) + 1 if shot_id in ids else None


def _slot(binding: dict[str, Any], default: int) -> int:
    m = re.search(r"(\d+)$", str(binding.get("audio_slot") or ""))
    return int(m.group(1)) if m else default


def _voice(entity: dict[str, Any]) -> str:
    return _en(entity.get("voice_persona_en") or entity.get("voice_persona"))


def _accent(task: dict[str, Any], cid: str) -> str:
    """"a Southern British English accent" of the locked voice (runtime voice_accent.py), "" when unknown."""
    try:
        _runtime_tools()
        import voice_accent  # noqa: PLC0415
        unit = {k: _machine(task, k) for k in ("character_entities", "speaker_voice_contract")}
        return voice_accent.clause(voice_accent.prompt_accent(unit, cid))
    except Exception:  # noqa: BLE001
        return ""


def _alike_voices(voices: list[dict[str, Any]], entities: dict[str, Any], names: dict[str, str]) -> str:
    """The fact for a clip where two or more women, or two or more men, speak (one took another's voice in E03 of
    ROAN "Everyday finds")."""
    out = []
    for word, sexes in (("women", ("女", "female")), ("men", ("男", "male"))):
        who = [names.get(str(b.get("character_id"))) or _en(b.get("speaker")) for b in voices
               if str((entities.get(str(b.get("character_id"))) or {}).get("gender") or "").strip().lower() in sexes]
        if len(who) > 1:
            out.append(f"{', '.join(who[:-1])} and {who[-1]} are different {word} with different voices; each line "
                       "keeps its own speaker's voice and accent")
    return "; ".join(out)


def with_accents(text: str, voices: list[dict[str, Any]]) -> str:
    """The writer's text with each known accent in that <Audio N>'s definition line (added where it was left out)."""
    head, mark, rest = text.partition("\nsummary:")
    for row in voices:
        accent, label = str(row.get("accent") or ""), str(row.get("label") or "")
        core = re.sub(r"^an? | accent$", "", accent)
        line = re.search(rf"^{re.escape(label)}[^\n]*", head, re.M) if core and label else None
        if line and core.lower() not in line.group(0).lower():
            head = head[:line.end()].rstrip(" .") + f", speaking with {accent}." + head[line.end():]
    return head + mark + rest


def _wardrobe_now(task: dict[str, Any], cid: str, base: Any) -> str:
    """The shot's wardrobe state when one is recorded, else the base wardrobe."""
    try:
        try:
            from tools.h3_provider_prompt_renderer import wardrobe_state_override  # noqa: PLC0415
        except ModuleNotFoundError:  # pragma: no cover
            from h3_provider_prompt_renderer import wardrobe_state_override  # type: ignore  # noqa: PLC0415
        unit = {"ordered_prompt_specs": _machine(task, "ordered_prompt_specs") or [],
                "character_entities": _machine(task, "character_entities") or []}
        return _en(wardrobe_state_override(unit, cid)) or _en(base)
    except Exception:  # noqa: BLE001
        return _en(base)


def corrections(task: dict[str, Any]) -> list[str]:
    """What a redo, a burned-text retry or a final fix must change, in the engine's own sentences."""
    out: list[str] = []
    rev = _machine(task, "h3_redo_revision")
    if isinstance(rev, dict):
        out += [_en(s) for s in rev.get("sentences") or []]
        out += [f"Last time one line was heard in the wrong voice: {_en(json.dumps(r, ensure_ascii=False))}" for r in rev.get("voice_lines") or []]
    out += [f"Measured problem: {_en(f)}" for f in _machine(task, "h3_redo_findings") or []]
    index = _machine(task, "h3_burn_retry")
    if index:
        if _machine(task, "h3_reference_sheet_crop"):
            out.append("The last take showed an identity sheet as its picture. Open on the scene in <Picture 1>; a sheet only says what a person looks like.")
        elif _machine(task, "h3_camera_wobble_retry"):
            out.append("The last take's camera drifted. The camera holds a static shot on a tripod.")
        else:
            out.append(f"Retry {index}: the last take had words burned into the picture. The lines are heard, not seen; describe the picture as clean film footage.")
    fix = _machine(task, "h3_final_fix")
    if isinstance(fix, dict) and fix.get("sentence"):
        out.append(_en(fix["sentence"]))
    if _machine(task, "h3_take_index"):
        out.append("This is a new take of the same clip: vary the camera and the timing of the actions.")
    return list(dict.fromkeys(x for x in out if x))


def _stamp(seconds: float) -> str:
    return f"{int(seconds // 60):02d}:{seconds % 60:06.3f}"


# ------------------------------------------------------------------------------------------------ exact checks
def normalise(text: str) -> str:
    """The model's answer as provider text: no fence, every heading on its own line, one blank line between sections."""
    text = str(text or "").strip()
    text = re.sub(r"^```[a-z]*\n|\n```$", "", text).strip()
    at = text.find("subject_definitions")
    text = text[at:] if at > 0 else text
    for name in SECTIONS:
        text = re.sub(rf"(?m)^[#* ]*{name}[* ]*:[* ]*", f"{name}:\n", text, count=1)
    text = re.sub(r":\n\n+", ":\n", text)
    return re.sub(r"\n{3,}", "\n\n", text).strip() + "\n"


def _words(text: str) -> str:
    return re.sub(r"[\W_]+", "", text).lower()


def repair(text: str, lines: list[tuple[str, str]], cuts: list[float]) -> str:
    """Put the exact words and exact cut times back where the model only changed punctuation, a tag or a few frames."""
    found = list(_D.finditer(text))
    if len(found) == len(lines) and all(_words(m.group(2)) == _words(w) for m, (_t, w) in zip(found, lines)):
        for m, (tag, words) in reversed(list(zip(found, lines))):
            text = text[:m.start()] + f"<d>[{tag}] {words}</d>" + text[m.end():]
    marks = list(_CUT.finditer(text))
    if len(marks) == len(cuts) and all(abs(int(m.group(2)) * 60 + float(m.group(3)) - c) <= CUT_TOLERANCE_S
                                       for m, c in zip(marks, cuts)):
        for m, c in reversed(list(zip(marks, cuts))):
            text = text[:m.start()] + f"[Shot {m.group(1)}] At {_stamp(c)}" + text[m.end():]
    return text


def check(text: str, *, lines: list[tuple[str, str]], cuts: list[float], pictures: int, audios: int,
          duration: float) -> list[str]:
    """What must be exact; [] when the text may be sent."""
    bad: list[str] = []
    at = -1
    for name in SECTIONS:
        pos = [m.start() for m in re.finditer(rf"(?m)^{name}:$", text)]
        if len(pos) != 1 or pos[0] < at:
            bad.append(f"Section `{name}:` must appear exactly once, on its own line, in the official order.")
        at = pos[0] if pos else at
    got = [(t.strip("[]"), w) for t, w in _D.findall(text)]
    if got != lines:
        bad.append("The <d> blocks must be exactly these, once each, in this order: "
                   + (" | ".join(f"<d>[{t}] {w}</d>" for t, w in lines) or "none (nobody speaks)"))
    shots = [int(m) for m in re.findall(r"(?m)^\[Shot (\d+)\]", text)]
    if shots != list(range(1, len(cuts) + 2)):
        bad.append(f"detailed_description needs {len(cuts) + 1} shot(s), each starting a line with its [Shot N].")
    times = [int(m) * 60 + float(s) for _n, m, s in _CUT.findall(text)]
    if [round(t, 3) for t in times] != [round(c, 3) for c in cuts]:
        bad.append("Cut times must be: " + (", ".join(f"[Shot {i}] At {_stamp(c)}" for i, c in enumerate(cuts, 2)) or "none, one continuous shot"))
    if any(t >= duration for t in times):
        bad.append(f"A cut lies outside the {duration:g} seconds.")
    for label, count in (("Picture", pictures), ("Audio", audios)):
        used = {int(n) for n in re.findall(rf"<{label} (\d+)>", text)}
        if used != set(range(1, count + 1)):
            bad.append(f"<{label} N> must use exactly the numbers {list(range(1, count + 1))}; the text uses {sorted(used)}.")
    defined = set(re.findall(r"(?m)^<Subject (\d+)>", text.split("\nsummary:")[0]))
    loose = set(re.findall(r"<Subject (\d+)>", text)) - defined
    if loose or not defined:
        bad.append(f"Every <Subject N> must be defined in subject_definitions; undefined: {sorted(loose)}.")
    if not re.search(r"(?m)^<Picture 1>[^\n]*\bfirst[- ]frame\b", text.split("\nsummary:")[0]) \
            or not re.search(r"(?m)^\[Shot 1\][^\n]{0,400}<Picture 1>", text):
        bad.append("Define <Picture 1> on its own line as the first frame of [Shot 1], and let [Shot 1] begin from <Picture 1> in its first sentence.")
    said = spoken_in_direction(text, lines)
    if said:
        bad.append("Acting direction repeats words of a line, and H3 speaks such words aloud. Describe only how the voice sounds; remove: " + " | ".join(said[:6]))
    if len(text) > RUNE_LIMIT:
        bad.append(f"The prompt is {len(text)} characters; the limit is {RUNE_LIMIT}.")
    outside = re.sub(r'"[^"\n]{1,80}"', "", _D.sub("", text))
    if _CJK.search(outside) or _MACHINE.search(text):
        bad.append("Write in English; other scripts only inside <d> or as quoted writing in the scene, and no internal ids.")
    return bad


# ------------------------------------------------------------------------------------------------ the two models
WRITER_TASK = """You write prompts for MiniMax-H3, a video model that also makes the sound. You are the director of one clip of a short drama. You get the facts of the clip and the pictures H3 will receive. Look at every picture before you write.

Write the six sections of MiniMax's full-reference format, following the official guide below. Write concrete, affirmative English: what is seen and heard, in order, as one clear chain of cause and effect. Say what is there rather than what must not be. detailed_description is 350-500 words, longer only when the dialogue needs it. Define every <Picture N> and <Audio N> you are given and use each one where it applies; define every <Subject N> before using it. Every dialogue line goes in once, copied exactly from the facts, with its <d> tag. Start each shot on its own line with [Shot N], and from the second shot use the given cut times exactly. A clip without cut times is one continuous shot.

When a voice has an accent in the facts, say it where you define that <Audio N> and again where that person speaks. When two women or two men speak in one clip, make plain at every line whose voice it is: each keeps the voice and the accent of their own <Audio N>.

Write about this clip only. Define a <Subject N> for each person, the place, and the few props this clip really shows or uses (usually four to seven subjects in all); leave out props that stay hidden or out of frame. Keep the whole prompt under 7,000 characters: the action matters more than lists.

Plan the seconds before you write. Give every action the time it takes in life: a blow, a parry or a turn under a second, a step or a reach about one second, a small gesture half a second. Never stretch one small movement over several seconds. In every second somebody or something visibly moves, and the first movement starts in the first half second. When the facts leave seconds over, fill them with what those people would do next, such as a step, a reach, a look that travels, a second hand joining in, or with a camera move, rather than with a held pose. In a talking shot the speaker's body moves with the line and the listener does something.

The story, the people, the props, the words and the timing are fixed. Where the facts are thin you may choose small, natural physical detail that fits. Where they list more than fits in the seconds, keep what the story needs.

Answer with the prompt only, from `subject_definitions:` to the end of `non_diegetic_music:`. No comments and no code fence.

# Production notes
{notes}

# Official guide, full-reference mode
{ref}

# Official guide, shared rules for shots, camera, speakers and sound
{base}"""

READER_TASK = """You are about to film a clip. You have only this prompt and these numbered pictures, the same things a video model with no other knowledge will get. <Audio N> are voice samples; you cannot hear them, and that is fine. H3 starts on <Picture 1>.

First, say in a few sentences what you would film, second by second: who is where, which hand does what, where each object goes. Then look for anything that would make the film wrong:
- words that do not match a picture (left/right, hands, who faces where, an object that is not there, clothes);
- an object or person that appears, doubles, changes hands or vanishes without a visible cause;
- something you had to guess, or two sentences that cannot both be true;
- a label whose picture shows something else, or is never explained;
- at a cut: something that was on the table, in a hand or worn just before and that the new shot could show, but does not mention;
- more action or speech than the seconds allow (about 5 Chinese characters, or 3 English or Spanish words, a second).

Then answer separately: where does the picture stand still, and for how long? Count as still any stretch where people only hold a position, press, stare or breathe. Speech alone is not movement.

Never ask for less movement, a held pose, or things kept touching. When movement and framing collide, suggest a path or a camera move that lets the movement happen.

Report at most the five points that would most change the film, and nothing else. Skip differences a viewer would not notice, do not ask for more style, and do not comment on the format.
Answer with JSON only: {"film": "...", "issues": [{"severity": "wrong" | "unclear", "where": "...", "problem": "...", "suggestion": "..."}], "still": [{"from_s": 0.0, "to_s": 0.0, "what": "...", "suggestion": "what could move there"}]}. Use "wrong" only when a viewer of the finished clip would notice an error, "unclear" when you had to guess. An empty list is a good answer."""


EDITS = """Answer with replacements only, as JSON: {"edits": [{"old": "...", "new": "..."}]}. Each "old" is copied exactly from your prompt, long enough to occur once; they are applied in order. Keep every section consistent with the change."""
REVISE = "Fix what is right and keep what works; reword rather than add, so the prompt does not grow. " + EDITS


def apply_edits(text: str, answer: str) -> str:
    """The prompt with the writer's replacements; an answer that is a whole prompt is taken as one.  ValueError when a
    replacement cannot be placed."""
    if answer.count("subject_definitions") and "non_diegetic_music" in answer and '"edits"' not in answer:
        return answer
    for edit in _json(answer).get("edits") or []:
        old, new = str(edit.get("old") or ""), str(edit.get("new") or "")
        if not old or text.count(old) != 1:
            raise ValueError(f"EDIT_NOT_PLACED:{old[:60]}")
        text = text.replace(old, new)
    return text


def _system(model: str) -> str:
    def read(name: str) -> str:
        return (GUIDE_DIR / name).read_text(encoding="utf-8").strip()
    base = read("base-en.md")
    start = base.find("### 4.2")
    end = base.find("## 5. Cases")
    return WRITER_TASK.format(notes=read("WRITER_NOTES.md"), ref=read("ref-en.md"), base=base[start:end].strip())


def _jpeg(path: str, long_side: int = IMAGE_LONG_SIDE) -> bytes:
    from PIL import Image  # noqa: PLC0415
    with Image.open(path) as im:
        im = im.convert("RGB")
        im.thumbnail((long_side, long_side))
        buf = io.BytesIO()
        im.save(buf, "JPEG", quality=88)
    return buf.getvalue()


Part = dict[str, Any]  # {"text": str} | {"jpeg": bytes}
Llm = Callable[..., tuple[str, float]]


def _runtime_tools() -> None:
    path = str(ROOT / "lines" / "nalu" / "runtime" / "tools")
    if path not in sys.path:
        sys.path.append(path)


def call_model(model: str, system: str, turns: list[tuple[str, list[Part]]], *, episode: str, tool: str) -> tuple[str, float]:
    """(text, credits) of one call on the line's own HopsAPI routes: the Messages API with the guide cached for Opus,
    chat/completions (cached automatically) for the GPT models.  Recorded in the episode's LLM spend file."""
    _runtime_tools()
    if model == OPUS:
        import opus_screenplay_writer as ow  # noqa: PLC0415
        messages = [{"role": role, "content": [
            {"type": "text", "text": p["text"]} if "text" in p else
            {"type": "image", "source": {"type": "base64", "media_type": "image/jpeg", "data": base64.b64encode(p["jpeg"]).decode()}}
            for p in parts]} for role, parts in turns]
        messages[0]["content"][-1]["cache_control"] = {"type": "ephemeral"}  # the revision re-reads facts + pictures
        key = os.environ.get("HOPSAPI_API_KEY") or ow.api_key(ROOT, Path(os.environ.get("NALU_RUNTIME_ROOT") or "."))
        if not key:
            raise RuntimeError("NO_KEY")
        data = ow.call(ow.request_body(system, messages, max_tokens=14000, effort="low", ttl="5m"), key,
                       post=lambda url, body, k, _t: ow.http_post(url, body, k, CALL_TIMEOUT_S))
        usage = data.get("usage") or {}
        cost = ow.credits(usage, "5m")
        _spend(model, cost, {k: v for k, v in usage.items() if isinstance(v, (int, float))}, episode, tool)
        if data.get("stop_reason") == "max_tokens":
            raise RuntimeError("WRITER_TRUNCATED")
        return ow.response_text(data), cost
    import direct_llm  # noqa: PLC0415
    client = direct_llm.client_from_env(episode=episode, tool=tool, category="llm_h3_prompt")
    if client is None:
        raise RuntimeError("NO_KEY")
    client.post = lambda url, body, headers, _t: direct_llm.http_post(url, body, headers, CALL_TIMEOUT_S)
    messages = [{"role": "system", "content": system}] + [
        {"role": role, "content": parts[0]["text"] if role == "assistant" else [
            {"type": "text", "text": p["text"]} if "text" in p else
            {"type": "image_url", "image_url": {"url": "data:image/jpeg;base64," + base64.b64encode(p["jpeg"]).decode()}}
            for p in parts]} for role, parts in turns]
    text, row = client.chat(model, messages, max_tokens=16000, tag=tool)
    if not text:
        raise RuntimeError(f"HTTP_{row.get('http_status')}:{str(row.get('error') or 'EMPTY')[:120]}")
    return text, float(row.get("credits") or 0)


def _spend(model: str, cost: float, usage: dict[str, Any], episode: str, tool: str) -> None:
    try:
        import llm_spend  # noqa: PLC0415
        llm_spend.record_call(model=model, credits=cost, usage=usage, tool=tool, category="llm_h3_prompt", episode=episode)
    except Exception:  # noqa: BLE001
        pass


def _picture_parts(refs: list[dict[str, Any]], images: list[bytes]) -> list[Part]:
    parts: list[Part] = []
    for n, data in enumerate(images, 1):
        parts += [{"text": f"<Picture {n}>:"}, {"jpeg": data}]
    return parts


def write(task: dict[str, Any], compiled: str, *, model: str, reader: str = "", previous_frame: str = "",
          previous_prompt: str = "", llm: Llm = call_model, deadline: float | None = None,
          budget: float | None = None) -> dict[str, Any]:
    """One unit: {status: PASS | FALLBACK, prompt, references, rounds: [...], credits, ...}.  A round is one writer
    text with its exact-check failures and the reader's notes."""
    reader = reader or DEFAULT_READER[model]
    episode, uid = str(task.get("episode") or ""), str(task.get("task_key") or task.get("unit_id") or "")
    deadline = deadline if deadline is not None else time.time() + UNIT_DEADLINE_S
    refs = references(task)
    lines, cuts = expected_lines(compiled), cut_times(task, compiled)
    known = facts(task, compiled, refs)
    audios = len([*(task.get("exact_dialogue_audio_urls") or []), *(task.get("reference_audio_urls") or [])])
    rules = {"lines": lines, "cuts": cuts, "pictures": len(refs), "audios": audios,
             "duration": float(task.get("duration_seconds") or 0)}
    images = [_jpeg(r["path"]) for r in refs]
    ask: list[Part] = [{"text": "# Facts of this clip\n" + json.dumps(known, ensure_ascii=False, indent=1)
                        + "\n\n# The pictures H3 receives"}, *_picture_parts(refs, images)]
    if previous_frame and Path(previous_frame).is_file():
        ask += [{"text": "For your eyes only, not sent to H3: the last frame of the clip before this one. Continue its state (hands, props, clothes, light)."},
                {"jpeg": _jpeg(previous_frame, 768)}]
    if previous_prompt:
        ask.append({"text": "The prompt of the last take, which needs the corrections listed in the facts. Rewrite it so the corrections are part of the scene; do not append them.\n\n" + previous_prompt})
    ask.append({"text": "Write the prompt."})
    out: dict[str, Any] = {"schema": VERSION, "unit_id": uid, "episode": episode, "writer": model, "reader": reader,
                           "facts": known, "references": refs, "rounds": [], "credits": 0.0, "status": "FALLBACK"}
    system = _system(model)
    turns: list[tuple[str, list[Part]]] = [("user", ask)]
    good = ""
    exact_tries = read_rounds = 0
    try:
        while True:
            text, cost = llm(model, system, turns, episode=episode, tool="h3_six_section.write")
            out["credits"] = round(out["credits"] + cost, 4)
            if out["rounds"]:
                try:
                    text = apply_edits(out["rounds"][-1]["prompt"], text)
                except ValueError as exc:  # once more, whole
                    out["rounds"][-1]["edit_error"] = str(exc)[:160]
                    text, cost = llm(model, system, [*turns, ("assistant", [{"text": text}]), ("user", [{
                        "text": "Those replacements could not be placed. Answer with the whole corrected prompt instead."}])],
                        episode=episode, tool="h3_six_section.write")
                    out["credits"] = round(out["credits"] + cost, 4)
            text = with_accents(repair(normalise(text), lines, cuts), known.get("voices") or [])
            bad = check(text, **rules)
            row: dict[str, Any] = {"prompt": text, "exact_failures": bad, "writer_credits": cost,
                                   "words": len(_section(text, "detailed_description").split())}
            out["rounds"].append(row)
            late = time.time() > deadline or (budget is not None and out["credits"] >= budget)
            if bad:
                exact_tries += 1
                if late or exact_tries > 2:
                    break
                turns = [turns[0], ("assistant", [{"text": text}]), ("user", [{"text": "Correct these points:\n- " + "\n- ".join(bad) + "\n\n" + EDITS}])]
                continue
            good = text
            if late or read_rounds >= MAX_ROUNDS:
                break
            read_rounds += 1
            try:
                seen, cost = llm(reader, READER_TASK, [("user", [{"text": "# Prompt\n" + text + f"\n\nVideo length: {rules['duration']:g} seconds.\n\n# Pictures"}, *_picture_parts(refs, images)])],
                                 episode=episode, tool="h3_six_section.read")
                out["credits"] = round(out["credits"] + cost, 4)
                notes = _json(seen)
            except Exception as exc:  # noqa: BLE001 -- no reader: the checked text goes
                row["reader_error"] = f"{type(exc).__name__}:{str(exc)[:160]}"
                break
            issues = [i for i in notes.get("issues") or [] if isinstance(i, dict) and i.get("problem")]
            for q in notes.get("still") or []:
                try:
                    held = float(q["to_s"]) - float(q["from_s"])
                except (KeyError, TypeError, ValueError, AttributeError):
                    continue
                if held > STILL_LIMIT_S:  # reported like any error: a clip that stands still is not a film
                    issues.append({"severity": "wrong", "kind": "still", "where": f"{q['from_s']}-{q['to_s']} s",
                                   "problem": f"The picture stands still for {held:.1f} s: {_en(q.get('what'))}",
                                   "suggestion": _en(q.get("suggestion")) or "put a real movement there"})
            row.update(reader_film=_en(notes.get("film"))[:1500], reader_issues=issues, reader_credits=cost)
            # a second reading that only had to guess here and there is good enough; so is an empty first one
            if not issues or (read_rounds == MAX_ROUNDS and not any(i.get("severity") == "wrong" for i in issues)):
                break
            told = "\n".join(f"- [{i.get('severity')}] {i.get('where', '')}: {i['problem']} Suggestion: {i.get('suggestion', '')}" for i in issues[:12])
            turns = [turns[0], ("assistant", [{"text": text}]), ("user", [{"text": "Someone who had only your prompt and the pictures read it. They did not see the facts, so a suggestion may be mistaken; the facts and the pictures decide. Their reading:\n"
                     + _en(notes.get("film"))[:1200] + "\n\nWhat they found:\n" + told + "\n\n" + REVISE}])]
    except Exception as exc:  # noqa: BLE001 -- a failed call keeps the last checked text, else the compiled prompt
        out["error"] = f"{type(exc).__name__}:{str(exc)[:200]}"
    if good:
        out.update(status="PASS", prompt=good, words=len(_section(good, "detailed_description").split()),
                   read_rounds=read_rounds)
    else:
        out["fallback_reason"] = out.get("error") or "EXACT_CHECK"
    return out


def _section(text: str, name: str) -> str:
    body = text.split(f"\n{name}:\n", 1)
    if len(body) < 2:
        return ""
    later = SECTIONS[SECTIONS.index(name) + 1:]
    return body[1].split(f"\n{later[0]}:\n", 1)[0] if later else body[1]


def _json(text: str) -> dict[str, Any]:
    text = str(text or "")
    a, b = text.find("{"), text.rfind("}")
    data = json.loads(text[a:b + 1])
    if not isinstance(data, dict):
        raise ValueError("READER_NOT_JSON")
    return data


# ------------------------------------------------------------------------------------------------ submitter entry
def store_dir(task: dict[str, Any]) -> Path:
    work = Path(os.environ.get("NALU_WORK_ROOT") or ROOT / "workflow" / "nalu")
    return work / str(task.get("episode") or "UNKNOWN") / "preproduction" / "six_section"


def _key(task: dict[str, Any], compiled: str, model: str) -> str:
    return hashlib.sha256(json.dumps([VERSION, model, compiled, task.get("reference_sha256") or [],
                                      int(task.get("duration_seconds") or 0), task.get("creative_attempt_ordinal"),
                                      task.get("retry_attempt")]).encode()).hexdigest()[:16]


def _spent(folder: Path) -> float:
    total = 0.0
    for path in folder.glob("*.json"):
        try:
            total += float(json.loads(path.read_text(encoding="utf-8")).get("credits") or 0)
        except (OSError, ValueError, TypeError, AttributeError):
            continue
    return total


def _previous(task: dict[str, Any], folder: Path) -> tuple[str, str]:
    """(the real last frame of the previous unit of the same scene, the prompt this unit was last sent with)."""
    uid = str(task.get("task_key") or "")
    chunk = _machine(task, "scene_chunk") or {}
    frame = ""
    m = re.match(r"(.*-VU-)(\d+)$", uid)
    if m and int(chunk.get("chunk_index") or 1) > 1:
        path = folder.parent / "real_final_frames" / f"{m.group(1)}{int(m.group(2)) - 1:0{len(m.group(2))}d}.png"
        frame = str(path) if path.is_file() else ""
    last = ""
    if corrections(task):
        rows = sorted(folder.glob(f"{uid}__*.json"), key=lambda p: p.stat().st_mtime)
        for path in reversed(rows):
            try:
                last = str(json.loads(path.read_text(encoding="utf-8")).get("prompt") or "")
            except (OSError, ValueError):
                continue
            if last:
                break
    return frame, last


def prepare(task: dict[str, Any], compiled: str, *, llm: Llm = call_model) -> dict[str, Any] | None:
    """What the submitter sends instead of the compiled prompt: {prompt, reference_images, reference_roles, record},
    or None (switch off, unit not suited, anything failed)."""
    if not writer():
        return None
    try:
        model = episode_writer(str(task.get("episode") or ""))
        if not model or (_setting() == AUTO and fight_clip(task)):
            return None
        folder = store_dir(task)
        path = folder / f"{task.get('task_key')}__{_key(task, compiled, model)}.json"
        with _LOCK:
            done = json.loads(path.read_text(encoding="utf-8")) if path.is_file() else None
        if not (isinstance(done, dict) and done.get("schema") == VERSION):
            cap = float(_config().get(CAP_KEY) or DEFAULT_CAP[model])
            left = cap - _spent(folder)
            if left <= 0:
                print(f"H3_SIX_SECTION {task.get('task_key')}: episode writing cap {cap:g} reached; compiled prompt", file=sys.stderr)
                return None
            frame, last = _previous(task, folder)
            started = time.time()
            done = write(task, compiled, model=model, reader=reader_for(model), previous_frame=frame,
                         previous_prompt=last, llm=llm, budget=left)
            done.update(seconds=round(time.time() - started, 1), compiled_prompt=compiled, key=path.stem.split("__")[-1])
            folder.mkdir(parents=True, exist_ok=True)
            tmp = path.with_suffix(f".{os.getpid()}.{threading.get_ident()}.part")
            tmp.write_text(json.dumps(done, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
            os.replace(tmp, path)
            print(f"H3_SIX_SECTION {task.get('task_key')}: {done['status']} writer={model} rounds={len(done['rounds'])} "
                  f"credits={done['credits']} {done.get('fallback_reason') or ''}", file=sys.stderr)
        if done.get("status") != "PASS" or not done.get("prompt"):
            return None
        refs = done["references"]
        return {"prompt": done["prompt"], "reference_images": [r["path"] for r in refs],
                "reference_roles": [r["role"] for r in refs],
                "record": {"version": VERSION, "writer": model, "reader": done.get("reader"), "record": str(path),
                           "rounds": len(done.get("rounds") or []), "credits": done.get("credits"),
                           "references_sent": [r["source_index"] for r in refs]}}
    except Exception as exc:  # noqa: BLE001 -- the writer never blocks a line
        print(f"H3_SIX_SECTION {task.get('task_key')}: {type(exc).__name__}: {str(exc)[:200]}; compiled prompt", file=sys.stderr)
        return None


def prewrite(tasks: list[tuple[dict[str, Any], str]], *, llm: Llm = call_model) -> None:
    """Write a wave's prompts side by side before its POSTs (the store makes ``prepare`` free afterwards)."""
    if not writer() or len(tasks) < 2:
        return
    with ThreadPoolExecutor(max_workers=PREWRITE_WORKERS) as pool:
        list(pool.map(lambda row: prepare(row[0], row[1], llm=llm), tasks))
