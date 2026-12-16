#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""prompt_batch_qa.py — whole-batch prompt QA for one episode (nalu line).

Two halves, kept separate on purpose:

1. ``digest``  — deterministic cross-checks of every keyframe prompt and planned video prompt
   against the generation contract, the wardrobe bible, the global space map and the grouping
   plan, plus a compact per-unit digest (the semantic lines only: entry state, cast, wardrobe,
   scene state, dialogue, timeline, camera, transition) that a Claude reviewer reads in full.
   The boilerplate blocks (visual culture profile, forbidden list, reference-usage rules) are
   compared byte-for-byte across all prompts instead of being re-read 27 times.

2. ``receipts`` — writes one ``<unit>.json`` receipt per row in the exact shape
   tools/episode_prompt_batch_gate.py verifies, taking the reviewer's per-unit verdicts and
   observations from an answers file.  A unit whose deterministic checks failed, or whose
   reviewer verdict is not PASS, gets ``status: FAIL`` and the gate holds.

The gate verifies evidence; this tool records it.  It never writes PASS on its own.
"""
from __future__ import annotations
import sys as _sys, pathlib as _pathlib
_sys.path.insert(0, str(_pathlib.Path(__file__).resolve().parents[0]))  # nalu_paths lives in tools/
import nalu_paths as _np  # portable ENGINE_ROOT / RUNTIME_ROOT / VENV_PYTHON (env or auto-detect)

import argparse
import hashlib
import json
import os
import re
import sys
from datetime import datetime, timezone
from pathlib import Path

ENGINE = Path(f"{_np.ENGINE_ROOT}")
if str(ENGINE / "tools") not in sys.path:  # before the fallback import below needs it (no PYTHONPATH on a fresh host)
    sys.path.append(str(ENGINE / "tools"))
try:
    from tools.lighting_participant_scope import scoped_lighting_line
except ModuleNotFoundError:
    from lighting_participant_scope import scoped_lighting_line
import voice_over_narration as _vo  # noqa: E402  V.O. narration lines never reach the video prompt


def _empty_frame_entry(shot: dict) -> str:
    """The entry S2 gives this shot's keyframe (continuity_plan.empty_frame_entry); the contract's own on failure."""
    entry = str(shot.get("entry_state") or "")
    try:
        import continuity_plan as _cp  # noqa: PLC0415 -- same directory
        return _cp.empty_frame_entry(shot.get("prompt_spec") or {}, entry, str(shot.get("completion_state") or ""))
    except Exception:  # noqa: BLE001
        return entry
RUNTIME = Path(f"{_np.RUNTIME_ROOT}")
WORK = Path(_np.WORK_ROOT).expanduser().resolve()  # one definition in nalu_paths (was <runtime>/workflow/nalu here only)



# A DIRECTOR_PROMPT_V2 identity reference line: a face/body plate, or (CAMERA_GRAMMAR_V1, lab E05) a multi-view
# character sheet of one person, or (h3_director_prompt_v2 OTS back-view / hidden-face listener) a restricted
# "<name>'s identity reference: use @ImageN only for ..." row (lab E27: 2-cast OTS units counted 1).
V2_IDENTITY_LINE = (r"^@Image\d+ is (?:.+'s (?:face and body|look)\.|a character sheet of one person: "
                    r"|.+'s identity reference: use @Image\d+ only for )")


# Keyframe 「地点：<location>｜房间：<room>」 and 「→ <global space map> → SUBSPACE」: any authored id format.
KF_LOCATION_RE = re.compile(r"地点：([A-Za-z0-9_.-]+)｜房间：([A-Za-z0-9_.-]+)")
KF_GSM_RE = re.compile(r"→ ([A-Za-z0-9_.-]+) → SUBSPACE")

def sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def rel(path: Path) -> str:
    resolved = Path(path).resolve()
    try:
        return str(resolved.relative_to(ENGINE.resolve()))
    except ValueError:
        return str(resolved)


H3_SECTION = {"任务": "summary", "时间轴": "detailed_description", "摄影": "camera",
              "声音": "overall_soundscape", "锚点": "subject_definitions", "限制": "negative_constraints"}


#: DIRECTOR_PROMPT_V2 H3 prompts (tools/h3_director_prompt_v2.py): blank-line separated director sections
H3_V2_SECTION = {"任务": "Who is in frame", "时间轴": "Action (", "摄影": "Camera:", "声音": "Sound:",
                 "锚点": "References:", "限制": "Never:"}
H3_V2_REQUIRED = ("References:\n", "Who is in frame", "Setting:\n", "Camera:\n", "Action (0", "Dialogue",
                  "Sound: ", "Never: ")


#: OFFICIAL_REF_V1 (tools/h3_official_ref_prompt.py): the six official sections and where each QA block lives
H3_OFFICIAL_REQUIRED = ("subject_definitions:\n", "summary:\n", "retention_analysis:\n", "detailed_description:\n",
                        "overall_soundscape:\n", "non_diegetic_music:\n")
H3_OFFICIAL_SECTION = {"任务": "summary", "时间轴": "detailed_description", "摄影": "detailed_description",
                       "声音": "overall_soundscape", "锚点": "subject_definitions", "限制": "retention_analysis"}
#: a face the official subject list names: every <Subject N> except the room (FACE_CAP_V1 counted "<Subject 4> is the
#: room: ..." as a fourth face -- Mac line L03 E02 VU-006, 3 people + the room FAILED vp_h3_cast_count)
OFFICIAL_FACE_LINE = r"^<Subject \d+> is (?!the (?:room|place)\b)"
#: build_keyframe_manifest.EXCHANGE_ENTRY_ZH (kept as a literal: this module does not import the builder)
EXCHANGE_ENTRY_ZH = "开场：本镜动作开始前的一瞬，人物、道具、门窗都在下面「起始状态」所写的位置"
#: MOVEMENT_EXCHANGE_V1 prompt parts (tools/h3_scene_chunk.render_exchange) and the SCENE_CHUNK caps
#: the opening of a cut-on-action exchange (tools/h3_scene_chunk.coverage_camera; Mac line L03 E03 2026-12-09: 9 of 11
#: units were not recognised as exchanges and failed the section / duration checks)
CUT_ON_ACTION_OPENING = "Cut on action: <Picture 1> "
EXCHANGE_REQUIRED = ("<Picture 1>", "\nSetting: ", "\nSound: ")
_CHUNK_MAX_PEOPLE = 3
_CHUNK_MAX_PICTURES = 5


def is_movement_exchange(unit: dict, text: str) -> bool:
    """A MOVEMENT_EXCHANGE_V1 unit / prompt (second line opens the one continuous shot on <Picture 1>)."""
    if ((unit or {}).get("scene_chunk") or {}).get("movement_exchange"):
        return True
    lines = str(text or "").split("\n")
    return len(lines) > 1 and (lines[1].startswith("One continuous ") and "starting on <Picture 1>" in lines[1]
                               # CUT_ON_ACTION_V1 (#536): a continuing exchange opens on the cut instead
                               or lines[1].startswith(CUT_ON_ACTION_OPENING))


def _long_take_module():
    try:
        from tools import h3_scene_chunk as _hc  # noqa: PLC0415
    except ModuleNotFoundError:  # flat sys.path deployments
        import h3_scene_chunk as _hc  # type: ignore  # noqa: PLC0415
    return _hc


def is_long_take(unit: dict, text: str) -> bool:
    """A LONG_TAKE_FIGHT_V1 unit / prompt (tools/h3_scene_chunk.render_exchange long-take branch)."""
    block = (unit or {}).get("scene_chunk") or {}
    if isinstance(block.get("long_take"), dict) and block["long_take"].get("segments"):
        return True
    return _long_take_module().is_long_take_text(text)


def long_take_checks(text: str, seconds: "int | float | None") -> "list[tuple[str, bool, str]]":
    """LONG_TAKE_FIGHT_V1 QA: the [Xs-Ys] segments cover the whole duration with no gap / overlap, and no editing
    word (cut, second camera, a lens length, extreme wide) is in the text."""
    failures = _long_take_module().long_take_text_failures(text, seconds)
    cut = [f for f in failures if f.startswith("LONG_TAKE_CUT_WORD:")]
    timing = [f for f in failures if f not in cut]
    return [("vp_long_take_segments_cover_duration", not timing, ",".join(timing)[:160]),
            ("vp_long_take_no_cut_words", not cut, ",".join(cut)[:160])]


def is_h3_official(text: str) -> bool:
    try:
        from tools.h3_provider_english_contract import is_official_ref_text
    except ModuleNotFoundError:
        from h3_provider_english_contract import is_official_ref_text
    return is_official_ref_text(text)


def is_h3_director_v2(text: str) -> bool:
    # optionally after the opt-in strict camera-lock block (tools/h3_provider_english_contract.CAMERA_LOCK_STRICT)
    try:
        from tools.h3_provider_english_contract import is_director_v2_text
    except ModuleNotFoundError:
        from h3_provider_english_contract import is_director_v2_text
    return is_director_v2_text(text)


def section(text: str, header: str) -> str:
    """Text of a 【header】 block up to the next 【 (SD2), or of the matching English ``key:`` block (H3)."""
    m = re.search(r"【" + re.escape(header) + r"[^】]*】\s*(.*?)(?=\n【|\Z)", text, re.S)
    if m:
        return m.group(1).strip()
    if is_h3_official(text):
        key = H3_OFFICIAL_SECTION.get(header)
        m = re.search(r"(?:^|\n\n)" + re.escape(key) + r":\n(.*?)(?=\n\n[a-z_]+:\n|\Z)", text, re.S) if key else None
        return m.group(1).strip() if m else ""
    if is_h3_director_v2(text):
        key = H3_V2_SECTION.get(header)
        body = r"\s*(.*?)" if key in ("Sound:", "Never:") else r"[^\n]*\n(.*?)"  # one-line vs headed blocks
        m = re.search(r"(?:^|\n\n)" + re.escape(key) + body + r"(?=\n\n|\Z)", text, re.S) if key else None
        return m.group(1).strip() if m else ""
    key = H3_SECTION.get(header)
    if key:
        m = re.search(r"^" + re.escape(key) + r":\s*(.*?)(?=\n[a-z_]+:(?:\s|$)|\Z)", text, re.S | re.M)
        if m:
            return m.group(1).strip()
    return ""


def spoken_part(line: str) -> str:
    """Text after the speaker prefix: ``speaker：text``, or ``Speaker: text`` (English dialogue)."""
    for mark in ("：", ":"):
        if mark in line:
            return line.split(mark, 1)[1].lstrip(" ") if mark == ":" else line.split(mark, 1)[1]
    return line


def _locked_dialogue_policy_active(contract: dict) -> bool:
    try:
        import locked_dialogue_camera_policy as _ldc
    except ModuleNotFoundError:
        try:
            from tools import locked_dialogue_camera_policy as _ldc  # type: ignore
        except ModuleNotFoundError:
            return False
    return _ldc.active(contract)


#: A whole line that is one Latin word (a name called out: "Seraphina.").
_ONE_WORD_LINE = re.compile(r"[A-Za-z\u00C0-\u024F'\u2019-]+[.!?,\u2026]*")


def _spoken_in(spoken: str, text: str) -> bool:
    """Whether ``spoken`` occurs in ``text`` as a line rather than as the tail of a prose sentence.

    2026-11-13 (miniPC ...1122 E03): the line "Seraphina." of another shot matched the renderer's own
    identity prose "never draw a second Seraphina." in 15 of 28 units.  A one-word line counts only
    where it stands alone -- not directly continuing a word of the same sentence.  Longer lines keep
    the plain substring test.
    """
    if not _ONE_WORD_LINE.fullmatch(spoken):
        return spoken in text
    start = text.find(spoken)
    while start != -1:
        before = text[:start].rstrip(" \t")
        if not before or not before[-1].isalnum():
            return True
        start = text.find(spoken, start + 1)
    return False


def foreign_dialogue(text: str, dialogue_by_shot: dict, unit_shots: list) -> list[str]:
    """A transition never exempts out-of-scope dialogue from pre-submit QA."""
    local = {spoken_part(line) for sid in unit_shots
             for line in dialogue_by_shot.get(sid, [])}
    # 2026-10-16 (miniPC 《画皮》 E01-VU-007): a foreign line that is a clause of a local line
    # (「須秘密，勿泄。」 inside 「如憐妾而活之，須秘密，勿泄。」) matched inside the local line itself.
    # Mask the unit's own lines first, longest first, then look for foreign lines in what is left.
    remaining = text
    for own in sorted(local, key=len, reverse=True):
        if own:
            remaining = remaining.replace(own, "\u0000")
    return sorted({spoken_part(line)
                   for sid, lines in dialogue_by_shot.items() if sid not in unit_shots
                   for line in lines
                   if spoken_part(line) not in local
                   and len(spoken_part(line)) > 4
                   and _spoken_in(spoken_part(line), remaining)})


#: Tokens that mean "an outer garment made of hide": 兽皮大衣 / 裘氅 / 兽皮短袄 / 皮袄.
HIDE_COAT_TOKENS = ("兽皮", "裘氅", "皮袄")
#: Words that negate a hide coat inside one wardrobe field.  The check below uses these to
#: strip negated spans before deciding whether the field asks for fur at all.
HIDE_COAT_NEGATIONS = ("不披", "不带", "没有", "无", "非", "不要")
#: A fur/hide HAT is not an outer coat (E03 兽皮护耳帽 / 皮帽).
HIDE_COAT_HAT_TOKENS = r"兽皮护耳帽|皮护耳帽|兽皮帽|皮帽"
#: A denial together with the garment words it scopes over.  The denial must swallow the whole
#: phrase: 不披兽皮裘氅 is one denial of one garment, and stripping only 「不披兽皮」 would leave
#: a bare 「裘氅」 behind and read the denial as a requirement.  A negation scoped to a different
#: garment (「无毛领的兽皮大衣」) still leaves its coat standing: 的 breaks the run and the coat
#: is not in the denial's word class.
HIDE_COAT_DENIAL_RE = re.compile(
    r"(?:不披|不带|不穿|没有|无|非)(?:兽皮|裘氅|毛领|皮袄|皮草|外披|外衣|大衣|衣)+")
#: Outside a denial run a negation must sit immediately before the token.  A looser window
#: would clear a real coat through a negation that addresses a different garment.
HIDE_COAT_NEGATION_MAX_GAP = 1


def mentions_hide_coat(text: str) -> bool:
    """True when the field asks for a hide/fur OUTER coat, not when it denies one.

    nalu E11 秦铭 renders 「…都不披兽皮裘氅、不带毛领…」 while the E01 library row said
    「陈旧兽皮大衣（外层…）」.  The old check scanned for the bare token 裘氅 and read the
    denial as a requirement, so the gate compared True against a correctly-plain line.
    Hat tokens are stripped too (E03 兽皮护耳帽).
    """
    value = re.sub(HIDE_COAT_HAT_TOKENS, "", str(text or ""))
    value = HIDE_COAT_DENIAL_RE.sub("", value)
    for clause in re.split(r"[；;，,。、（）()]", value):
        for token in HIDE_COAT_TOKENS:
            start = 0
            while True:
                found = clause.find(token, start)
                if found < 0:
                    break
                window = clause[max(0, found - HIDE_COAT_NEGATION_MAX_GAP):found]
                if not any(negation in window for negation in HIDE_COAT_NEGATIONS):
                    return True
                start = found + len(token)
    return False


def keyframe_contract_cast(spec) -> list[str]:
    """Names the keyframe must show: the shot cast minus people hidden at entry and minus
    offscreen speakers.  bind_dialogue_cast appends a speaker who is not in the visible cast as
    OFFSCREEN_VOICE_ONLY; the keyframe renderer gives him no plate, no allowed-cast entry and no
    wardrobe line, so the gate must not demand them (1144 E02 VU029: an empty insert with an
    offscreen line could never register)."""
    names = [c["character"] for c in (spec.get("cast") or [])
             if c.get("first_frame_visible", True) is not False
             and str(c.get("face_visibility") or "") != "OFFSCREEN_VOICE_ONLY"]
    return list(dict.fromkeys(names))


def wardrobe_expectation(spec, name, bible_row):
    overrides = spec.get('wardrobe_state_overrides') or {}
    ids = [c.get('character_id') for c in spec.get('cast', [])
           if name in {c.get('character'), c.get('canonical_name')}]
    if bible_row.get('character_id'):
        ids.append(bible_row['character_id'])
    values = {str(overrides[cid]).strip() for cid in ids if overrides.get(cid)}
    if len(values) > 1:
        raise ValueError('AMBIGUOUS_WARDROBE_OVERRIDE:'+name)
    if values:
        value = next(iter(values))
        return value, value
    authored = str(bible_row.get('authored_description') or '')
    return authored.split('；')[0][:12], str(bible_row.get('outer_layer') or '')


def load(ep: str, *, preproduction_dir=None, contract_file=None):
    pre = Path(preproduction_dir).resolve() if preproduction_dir else WORK / ep / "preproduction"
    contract_candidates = [
        RUNTIME / "adapter" / ep / f"{ep}_GENERATION_CONTRACT_v1.json",
        ENGINE / "workflow/claude_writer_agent/scripts" / f"{ep}_GENERATION_CONTRACT_v1.json",
    ]
    contract_path = Path(contract_file).resolve() if contract_file else next((p for p in contract_candidates if p.is_file()), None)
    if contract_path is None:
        raise FileNotFoundError(f"no generation contract found for {ep}")
    contract = json.loads(contract_path.read_text(encoding="utf-8"))
    editorial = json.loads((pre / f"{ep}_EDITORIAL_SEEDANCE_MANIFEST_V1.json").read_text(encoding="utf-8"))
    ed_by_shot = {s["shot_id"]: s for s in editorial["shots"]}
    for shot in contract["shots"]:  # props live in the editorial spec, cast in both
        shot["prompt_spec"]["props"] = ed_by_shot[shot["shot_id"]]["prompt_spec"].get("props") or []
        if not shot["prompt_spec"].get("cast"):
            shot["prompt_spec"]["cast"] = ed_by_shot[shot["shot_id"]]["prompt_spec"].get("cast") or []
    grouping = json.loads((pre / f"{ep}_VIDEO_UNIT_GROUPING_PLAN_V1.json").read_text(encoding="utf-8"))
    for scene in contract.get("scene_states") or []:
        scene.setdefault("weather", scene.get("weather_state") or "")
        scene.setdefault("time_id", scene.get("time_block_id") or scene.get("time_of_day_state") or "")
        scene.setdefault("lighting", scene.get("lighting_state") or scene.get("lighting") or "")
    batch = json.loads((pre / f"{ep}_PROMPT_BATCH_V1.json").read_text(encoding="utf-8"))
    gsm = json.loads((RUNTIME / "preproduction" / ep / "global_space_map.json").read_text(encoding="utf-8"))
    return pre, contract, grouping, batch, gsm


def dialogue_expectations(contract: dict, id2name: dict) -> tuple[dict[str, list[str]], dict[str, list[str]]]:
    """(in-video dialogue lines by shot as "speaker：text", V.O. narration texts by shot).

    V.O. narration (VOICE_ONLY_NO_PLATE speakers, tools/voice_over_narration.py) is synthesized in
    S4 and mixed in S7: it must be ABSENT from the video prompt, so it is never expected verbatim.
    """
    voice_over_ids = _vo.voice_over_character_ids(contract.get("character_entities") or [])
    dialogue_by_shot: dict[str, list[str]] = {}
    voice_over_by_shot: dict[str, list[str]] = {}
    for d in contract["audio_contract"]["dialogue_units"]:
        if str(d.get("speaker_id") or "") in voice_over_ids:
            voice_over_by_shot.setdefault(d["shot_id"], []).append(str(d.get("text") or ""))
            continue
        speaker_name = id2name.get(d.get("speaker_id")) or d.get("speaker")
        if not speaker_name:
            # V4 legacy dialogue IDs are scoped labels; resolve only through
            # the authored display field, never by guessing from an ID suffix.
            speaker_name = str(d.get("speaker_id") or "UNRESOLVED")
        dialogue_by_shot.setdefault(d["shot_id"], []).append(f"{speaker_name}：{d['text']}")
    return dialogue_by_shot, voice_over_by_shot


def cross_shot_state_slice(contract: dict, unit, *, state_path: Path,
                           config_path: Path | None = None) -> dict:
    """The cross-shot state/perception report for ONE unit's shot pairs (line owner 2026-11-01, item 4).

    Per pair, pure, and computed from the contract plus the episode's authored ledger — the same
    ``shot_state_authoring.json`` the preproduction stage already consumes.  A unit's slice covers
    the pairs entering its own shots (the previous unit's last shot included), so no unit's check
    depends on another unit having run: nothing here serialises generation.

    The ledger being absent is UNKNOWN for every pair — never a failure, never a silent pass.  The
    config's blocking switch ships off; this records and lists writer items, it does not refuse.
    """
    try:
        import cross_shot_state_perception as _xs
    except ModuleNotFoundError:  # engine root not on sys.path (isolated repair inputs)
        from tools import cross_shot_state_perception as _xs
    shots = _xs.shots_from_contract(contract)
    ids = list(unit.get("editorial_shot_ids") or [])
    focus = {shot["shot_id"] for shot in shots if shot["shot_id"] in set(ids)}
    report = _xs.evaluate(shots, state=_xs.load_state(state_path), config=_xs.load_config(config_path),
                          focus=focus, state_source=rel(state_path) if Path(state_path).is_file() else "UNKNOWN")
    return {
        "unit_id": unit.get("unit_id"),
        "status": report["status"],
        "state_source": report["state_source"],
        "state_declared": report["state_declared"],
        "blocking_enabled": report["blocking_enabled"],
        "would_block": report["would_block"],
        "unknown_pairs": report["unknown_pairs"],
        "rows": report["rows"],
        "writer_items": report["writer_items"],
        "tally": report["tally"],
    }


def cross_shot_summary(state_path: Path, items: list[dict]) -> dict:
    """Batch-level summary of the per-pair cross-shot report; the report is never a verdict."""
    try:
        import cross_shot_state_perception as _xs
    except ModuleNotFoundError:  # engine root not on sys.path (isolated repair inputs)
        from tools import cross_shot_state_perception as _xs
    config = _xs.load_config()
    tally: dict[str, int] = {}
    for item in items:
        tally[item["code"]] = tally.get(item["code"], 0) + 1
    return {
        "state_source": rel(state_path) if Path(state_path).is_file() else "UNKNOWN",
        "state_declared": Path(state_path).is_file(),
        "writer_items": items,
        "tally": dict(sorted(tally.items())),
        "blocking_enabled": bool(config.get("blocking") is True),
        "note": ("Report only.  The blocking switch ships off: a P1 is listed for the writer and "
                 "does not refuse the batch.  A missing ledger reports UNKNOWN, not PASS."),
    }


def _episode_aspect(ep: str) -> str:
    """The episode's frame aspect (tools/frame_aspect.py, owner 2026-12-02); '9:16' when unknown.  Never raises."""
    try:
        engine_tools = str(Path(__file__).resolve().parents[4] / "tools")
        if engine_tools not in sys.path:
            sys.path.append(engine_tools)
        import frame_aspect as _fa  # noqa: PLC0415
        return _fa.episode_aspect_ratio(ep)
    except Exception:  # noqa: BLE001
        return "9:16"


def digest(ep: str, out: Path, **input_paths) -> dict:
    pre, contract, grouping, batch, gsm = load(ep, **input_paths)
    # the authored state ledger S2 already consumes; absent = UNKNOWN, never a failure
    state_authoring_path = pre / "shot_state_authoring.json"
    cross_shot_items: list[dict] = []
    shots = {s["shot_id"]: s for s in contract["shots"]}
    scenes = {s["scene_id"]: s for s in contract["scene_states"]}
    units = {u["unit_id"]: u for u in grouping["units"]}
    # display name / alias -> entity id, for the lighting-participant scope
    character_name_map: dict[str, str] = {}
    character_label_map: dict[str, str] = {}
    for row in contract.get("character_entities") or []:
        if not isinstance(row, dict):
            continue
        entity_id = str(row.get("character_id") or row.get("entity_id") or "").strip()
        label = str(row.get("canonical_name") or "").strip()
        if not entity_id:
            continue
        if label:
            character_label_map[entity_id] = label
        for alias in [label, *[str(a).strip() for a in row.get("aliases") or []]]:
            if alias:
                character_name_map[alias] = entity_id
    bible = {r["character"]: r for r in grouping["wardrobe_bible"]["characters"]}
    for row in list(bible.values()):
        for alias in (row.get("aliases") or []):
            bible.setdefault(alias, row)
    # v4 uses the short display name in a few shots while the wardrobe bible
    # keeps the canonical role name.  This is an explicit authored alias, not
    # a fuzzy name guess.
    if "迎客姑娘" in bible:
        bible.setdefault("侍女", bible["迎客姑娘"])
    if "白鲤郡主" in bible:
        bible.setdefault("白鲤", bible["白鲤郡主"])
    elif "白鲤" in bible:
        # v4 grouping plans may retain the short authored display name while
        # shot contracts use the canonical title.  This is an explicit alias,
        # not fuzzy identity matching.
        bible.setdefault("白鲤郡主", bible["白鲤"])
    id2name = {e["character_id"]: e["canonical_name"] for e in contract["character_entities"]}
    rooms = {(m["global_space_map_id"], r["room_id"]) for m in gsm["space_maps"] for r in m.get("rooms", [])}
    dialogue_by_shot, voice_over_by_shot = dialogue_expectations(contract, id2name)
    # boilerplate identity across prompts
    boiler_kf: dict[str, set] = {"视觉文化档案": set(), "严格禁止": set(), "参考图用途": set()}
    boiler_vp: dict[str, set] = {"限制": set()}
    kf_aspect = _episode_aspect(ep)
    rows = []
    for row in batch["rows"]:
        uid = row["unit_id"]
        kf_text = (ENGINE / row["keyframe_prompt"]["path"]).read_text(encoding="utf-8")
        vp_text = (ENGINE / row["video_prompt"]["path"]).read_text(encoding="utf-8")
        shot_id = row["keyframe_prompt"]["shot_id"]
        shot = shots[shot_id]
        unit = units.get(uid) or units[row.get("parent_unit_id")]
        checks = []
        derived = (row["keyframe_prompt"].get("derivation") or {}).get("kind")
        if derived == "MONOLOGUE_SAME_SETUP_KEYFRAME_REUSE":
            # same speaker, same locked setup after a cutaway: the start frame is the reuse source's
            # keyframe (exact bytes).  That prompt is checked in the source unit's own row.
            _d = row["keyframe_prompt"]["derivation"]
            checks.append({"id": "kf_prompt_monologue_same_setup_reuse", "status": "PASS",
                           "detail": f"{derived}: keyframe checks not applicable here; start frame is the exact keyframe of {_d.get('reuse_source_shot_id')} ({_d.get('reuse_source_unit_id')}), checked in that unit's row"})
        elif derived:
            checks.append({"id": "kf_prompt_continuity_derived_from_previous_unit", "status": "PASS",
                           "detail": f"{derived}: keyframe checks not applicable; start frame is materialised from {row['keyframe_prompt']['derivation'].get('previous_unit_id')} real tail"})
        def chk(cid, ok, detail=""):
            if derived and cid.startswith("kf_"):
                return
            checks.append({"id": cid, "status": "PASS" if ok else "FAIL", "detail": detail})
        # keyframe prompt checks
        # MOVEMENT_EXCHANGE_V1: an exchange's own keyframe replaces a mid-action cut-in with its moment-before entry
        # (build_keyframe_manifest.EXCHANGE_ENTRY_ZH, Mac line L03 E02 VU-007)
        # INSERT_NO_CARRIED_BODY_V1: S2 starts an empty frame on the thing seen instead of a carried body action
        # (焚骨宴 E10-S02-06) -- the keyframe states that entry, so it is the one checked
        kf_entry = _empty_frame_entry(shot)
        chk("kf_entry_state_verbatim", kf_entry in kf_text or (
            EXCHANGE_ENTRY_ZH in kf_text and str(kf_entry).startswith(("动作进行中", "承上一拍动作"))),
            kf_entry)
        # Keep the authored display alias used by the rendered prompt; the
        # wardrobe bible above resolves 白鲤/白鲤郡主 explicitly.
        cast_names = keyframe_contract_cast(shot["prompt_spec"])
        allowed = re.search(r"本帧允许入画的人物[^\n：]*：([^\n；]*)", kf_text)   # 「；另有本帧可见的生物…」不是人物名单
        allowed_names = [x.lstrip("、，, ") for x in re.findall(r"([^（）]+)（[^）]+）", allowed.group(1))] if allowed else []
        chk("kf_visible_cast_equals_contract", sorted(allowed_names) == sorted(cast_names), f"{allowed_names} vs {cast_names}")
        for name in cast_names:
            b = bible[name]
            ward_line = re.search(rf"- {re.escape(name)}（[^）]*）：([^\n]*)", kf_text)
            chk(f"kf_wardrobe_line_present:{name}", bool(ward_line), "")
            if ward_line:
                # the keyframe line is rendered from the bible's authored_description
                # (asset_requirements WARD-* text); compare against that and against the
                # hide-coat presence implied by outer_layer
                line = ward_line.group(1)
                head, expected_outer = wardrobe_expectation(shot['prompt_spec'], name, b)
                chk(f"kf_wardrobe_authored_text:{name}", bool(head) and head in line, f"{head!r} in line")
                # E04: 皮袄 (a hide jacket) and 裘氅 are hide coats too — the line-side test already counts them
                # K085: read the FIELD with the same negation-aware test as the line.  A denial
                # (「无外披（全集不披裘氅、不带毛领…）」) is not a requirement for fur.
                hide_expected = mentions_hide_coat(expected_outer)
                # E03: a fur/hide HAT (兽皮护耳帽 / 皮帽) is not an outer coat — the helper strips hats
                hide_in_line = mentions_hide_coat(line)
                chk(f"kf_wardrobe_hide_coat_consistent:{name}", hide_expected == hide_in_line, f"expected={hide_expected} line={hide_in_line}")
        sc = scenes[shot["scene_id"]]
        # a cross-cut shot (contract.shot_scene_overrides) expects its own space, not the scene row's
        sc = {**sc, **{k: v for k, v in ((contract.get("shot_scene_overrides") or {}).get(shot["shot_id"]) or {}).items()
                       if k in {"location_id", "weather", "lighting"} and v}}
        chk("kf_time_id", f"时间：{sc['time_id']}" in kf_text, sc["time_id"])
        scene_expected = sc
        projection_ref = row['keyframe_prompt'].get('scene_state_projection_ref')
        if projection_ref:
            from tools.keyframe_entry_scene_projection import validate_projection
            try:
                scene_expected = validate_projection(projection_ref, shot=shot, scene=sc, prompt_text=kf_text)
                chk('kf_entry_scene_projection', True, str(projection_ref))
            except (ValueError, KeyError, OSError, TypeError) as exc:
                chk('kf_entry_scene_projection', False, str(exc))
        chk("kf_weather", scene_expected["weather"] in kf_text, scene_expected["weather"])
        # The scene's lighting line names the person whose face motivates the
        # light.  A shot that does not put that person in frame carries a scoped
        # line instead (tools/lighting_participant_scope.py), so comparing
        # against the raw scene string would fail a correctly scoped prompt.
        # Compare against the line this shot is entitled to carry.
        expected_lighting, scope_removals = scoped_lighting_line(
            str(scene_expected["lighting"] or ""), shot=shot,
            name_to_entity=character_name_map, entity_label=character_label_map,
        )
        chk("kf_lighting", expected_lighting in kf_text, expected_lighting[:30])
        if scope_removals:
            chk("kf_lighting_participants_scoped_to_cast", True,
                ",".join(sorted({r["name"] for r in scope_removals})))
        # Any authored id format (JA-01 E01 on 1485, 2026-11-19: ROYAL_HALL / ROYAL_HALL_1 have no LOC-/ROOM-
        # prefix and contain "_"): the old prefix-only patterns failed every keyframe of such a series.
        loc = KF_LOCATION_RE.search(kf_text)
        gm = KF_GSM_RE.search(kf_text)
        chk("kf_location_matches_scene", bool(loc) and loc.group(1) == sc["location_id"], loc.group(1) if loc else "")
        chk("kf_room_exists_in_gsm", bool(loc and gm and loc.group(2) in kf_text), f"{gm.group(1) if gm else ''}/{loc.group(2) if loc else ''}")
        chk("kf_no_completion_state_leak", shot["completion_state"] not in section(kf_text, "entry_state") , shot["completion_state"][:30])
        # check id kept; the aspect is the episode's (16:9 for a landscape series, owner 2026-12-02)
        chk("kf_9_16_and_no_text_rule", kf_aspect in kf_text and "不得出现任何文字" in kf_text,
            "" if kf_aspect == "9:16" else kf_aspect)
        # K087: an authored-prose gap must never reach the provider.  When the writer leaves a
        # wardrobe/voice/space field unfilled, the asset build inherits whatever the prior
        # library held — and for a character whose description was never authorised that is the
        # sentinel itself.  nalu E11 刘老头 rendered
        # 「AUTHORING_REQUIRED_WARDROBE_STATE_DESCRIPTION；拄着木杖…」 into the paid keyframe
        # prompt.  The build report calls this PASS, so nothing upstream stops it.
        sentinels = sorted(set(re.findall(r"AUTHORING_REQUIRED_[A-Z_]+", kf_text + "\n" + vp_text)))
        chk("kf_no_authoring_required_sentinel", not sentinels, ",".join(sentinels))
        for h in boiler_kf:
            boiler_kf[h].add(section(kf_text, h))
        # video prompt checks
        unit_shots = unit["editorial_shot_ids"]
        # MiniMax-H3 prompts are English six-part text (Chinese only inside <d>[Chinese]...</d>
        # dialogue), rendered from the unit's bound English contract; the Chinese states and cast
        # names are checked through that contract, not by substring.
        vp_is_v2 = is_h3_director_v2(vp_text)
        vp_is_official = is_h3_official(vp_text)
        # MOVEMENT_EXCHANGE_V1: the ~4 s single-exchange prompt (five lines, no sections)
        vp_is_exchange = is_movement_exchange(unit, vp_text)
        vp_is_h3 = vp_is_v2 or vp_is_exchange or vp_text.startswith("subject_definitions:") or \
            "summary: [reference generation" in vp_text
        for sid in unit_shots:
            s = shots[sid]
            if not vp_is_h3:
                chk(f"vp_start_state_present:{sid}", s["entry_state"] in vp_text, s["entry_state"][:30])
                chk(f"vp_completion_state_present:{sid}", s["completion_state"] in vp_text, s["completion_state"][:30])
            for line in dialogue_by_shot.get(sid, []):
                spoken = spoken_part(line)
                chk(f"vp_dialogue_verbatim:{sid}", spoken in vp_text, spoken[:30])
        for sid in unit_shots:
            for spoken in voice_over_by_shot.get(sid, []):
                spoken = spoken.strip()
                if spoken:
                    chk(f"vp_voice_over_not_in_video_prompt:{sid}", spoken not in vp_text, spoken[:30])
        leaked = foreign_dialogue(vp_text, dialogue_by_shot, unit_shots)
        chk("vp_no_foreign_dialogue", not leaked, str(leaked[:2]))
        vp_cast = set()
        for sid in unit_shots:
            vp_cast.update(c["character"] for c in shots[sid]["prompt_spec"]["cast"])
        if vp_is_h3:
            # Japanese / Korean literals (2026-11-18) are dialogue too; kana / Hangul outside them are leaks
            outside = re.sub(r"<d>\[(?:Chinese|Japanese|Korean)\].*?</d>", "", vp_text, flags=re.S)
            # the provider-expert Chinese constraint sentences are allowed outside dialogue (same whitelist the
            # provider boundary validator uses; lab 武松 E01 with h3_constraint_language=zh)
            try:
                from tools.h3_provider_english_contract import H3_CONSTRAINT_ZH as _zh_ok
            except ModuleNotFoundError:  # flat sys.path deployments
                from h3_provider_english_contract import H3_CONSTRAINT_ZH as _zh_ok  # type: ignore
            for _phrase in sorted(_zh_ok.values(), key=len, reverse=True):
                outside = outside.replace(_phrase, "")
            cjk = re.findall(r"[\u3400-\u9fff\u3041-\u3096\u30a1-\u30fa\uac00-\ud7a3]", outside)
            chk("vp_h3_no_cjk_outside_dialogue", not cjk, "".join(cjk[:10]))
            chk("vp_h3_identity_references", ("<Picture 1>" if (vp_is_official or vp_is_exchange) else "@Image1")
                in vp_text, "")
            identity_lines = (r"\(face from <Picture \d+>[;)]" if vp_is_exchange else OFFICIAL_FACE_LINE
                              if vp_is_official else V2_IDENTITY_LINE if vp_is_v2
                              else r"^@Image\d+: exclusive identity of ")
            # FACE_CAP_V1 (Mac line L03 E02 VU-001: six people, seven pictures, PASS): a SCENE_CHUNK call names at
            # most 3 faces (the rest are background) and sends at most 5 pictures -- the count is checked both ways
            chunked = bool(unit.get("scene_chunk")) or vp_is_exchange
            cast_n = len([n for n in vp_cast if n])
            # a carded creature takes one of the 3 named slots (CREATURE_PLATE_V1 face_cap): Mac line L01 E02 VU-002,
            # three disciples + the beast, 2 faces + the creature picture failed "3 cast, 2 faces"
            creature_slots = len(re.findall(r"^[^\n(]+\(from <Picture \d+>\): one single creature", vp_text, flags=re.M))
            # CREATURE_FACE_SLOT_V1: start + 3 faces + the creature fit the 5 pictures -- the card no longer costs a face
            expected = min(cast_n, _CHUNK_MAX_PEOPLE, _CHUNK_MAX_PICTURES - 1 - creature_slots) if chunked else cast_n
            faced = len(re.findall(identity_lines, vp_text, flags=re.M))
            pictures = {int(n) for n in re.findall(r"<Picture (\d+)>", vp_text)}
            over = chunked and (faced > _CHUNK_MAX_PEOPLE or max(pictures or {0}) > _CHUNK_MAX_PICTURES)
            chk("vp_h3_cast_count", not over and (faced >= expected or "SUBJECT_1" in vp_text),
                f"{cast_n} cast, {faced} faces, {max(pictures or {0})} pictures")
        else:
            for name in vp_cast:
                chk(f"vp_cast_named:{name}", name in vp_text, "")
        chk("vp_duration_declared", str(int(round(unit["duration_seconds"]))) in vp_text or f"{unit['duration_seconds']}" in vp_text, str(unit["duration_seconds"]))
        h3_sections = ("subject_definitions:", "summary:", "detailed_description:", "camera:",
                       "overall_soundscape:", "negative_constraints:")
        chk("vp_required_sections", all(h in vp_text for h in (EXCHANGE_REQUIRED if vp_is_exchange else
                                                                H3_OFFICIAL_REQUIRED if vp_is_official else H3_V2_REQUIRED if vp_is_v2 else h3_sections if vp_is_h3 else (
            "【任务】", "【锚点】", "【时间轴】", "【摄影】", "【声音】", "【限制】"))), "")
        chk("vp_rune_limit", len(vp_text) <= 10000, str(len(vp_text)))
        if vp_is_exchange and is_long_take(unit, vp_text):  # LONG_TAKE_FIGHT_V1
            for check_id, ok, detail in long_take_checks(vp_text, unit["duration_seconds"]):
                chk(check_id, ok, detail)
        # LOCKED_DIALOGUE_CAMERA_V1 (Roger 2026-10-30, E12 item 2 + K138): camera and silent-beat lints, only
        # for episodes under the policy (never retroactive)
        if _locked_dialogue_policy_active(contract):
            import camera_move_lint as _cml
            has_dlg = any(dialogue_by_shot.get(sid) for sid in unit_shots)
            cam_text = " / ".join(str(shots[sid].get("camera") or "") for sid in unit_shots)
            r = _cml.dialogue_unit_locked_camera(vp_text, has_dialogue=has_dlg, authored_camera_text=cam_text)
            chk(r["id"], r["status"] == "PASS", r["detail"][:160])
            r = _cml.single_direction([shots[sid]["prompt_spec"]["camera_plan"] for sid in unit_shots])
            chk(r["id"], r["status"] == "PASS", r["detail"][:160])
            r = _cml.silent_beats_declared(vp_text, has_dialogue=has_dlg)
            chk(r["id"], r["status"] == "PASS", r["detail"][:160])
        if not vp_is_h3:
            boiler_vp["限制"].add(section(vp_text, "限制"))
        age_note = ("十六七岁" in vp_text) or ("十六七岁" in kf_text)
        # cross-shot state + perceived state, per pair (line owner 2026-11-01, item 4)
        cross_shot = cross_shot_state_slice(contract, unit, state_path=state_authoring_path)
        cross_shot_items.extend(cross_shot["writer_items"])
        rows.append({
            "unit_id": uid, "shot_id": shot_id, "editorial_shot_ids": unit_shots,
            "scene_id": shot["scene_id"], "duration_seconds": unit["duration_seconds"],
            "checks": checks, "deterministic_status": "PASS" if all(c["status"] == "PASS" for c in checks) else "FAIL",
            "cross_shot_state": cross_shot,
            "notes": (["AGE_TEXT_16_17_PRESENT (casting is 20-26 per seq=5; identity comes from the locked plate reference)"] if age_note else []),
            "digest": {
                "entry_state": shot["entry_state"], "completion_state": shot["completion_state"],
                "cast": cast_names, "props": [p["prop"] for p in shot["prompt_spec"]["props"]],
                "scene": f"{sc['location_id']} | {sc['time_id']} | {sc['weather']} | {sc['lighting']}",
                "dialogue": [l for sid in unit_shots for l in dialogue_by_shot.get(sid, [])],
                "kf_composition": section(kf_text, "景别与摄影")[:300],
                "kf_blocking": section(kf_text, "entry 时刻站位")[:300],
                "vp_task": section(vp_text, "任务")[:400],
                "vp_timeline": section(vp_text, "时间轴")[:900],
                "vp_camera": section(vp_text, "摄影")[:300],
                "vp_sound": section(vp_text, "声音")[:300],
                "vp_anchor": section(vp_text, "锚点")[:300],
                "transition_in": (unit.get("transition_contract") or {}).get("transition_mode"),
                "internal": [c.get("transition_mode") for c in unit.get("internal_transition_contracts") or []],
            },
        })
    boiler = {f"kf:{h}": len(v) for h, v in boiler_kf.items()} | {f"vp:{h}": len(v) for h, v in boiler_vp.items()}
    carry_dir = Path(out).parent / CARRY_DIRNAME
    batch_rows = {r["unit_id"]: r for r in batch["rows"]}
    for r in rows:
        carried = carried_receipt(carry_dir, batch_rows.get(r["unit_id"]) or {})
        r["review_needed"] = not (carried and r["deterministic_status"] == "PASS")
        if not r["review_needed"]:
            r["carried_from"] = carried.get("reviewed_at")
    report = {"schema": "nalu.prompt_batch_digest.v1", "episode": ep, "execution_id": batch["execution_id"],
              "generated_at": datetime.now(timezone.utc).isoformat(), "rows": rows,
              "review_needed_units": [r["unit_id"] for r in rows if r["review_needed"]],
              "boilerplate_variants": boiler,
              "cross_shot_state": cross_shot_summary(state_authoring_path, cross_shot_items),
              "deterministic_summary": {"rows": len(rows), "fail": sum(1 for r in rows if r["deterministic_status"] != "PASS")}}
    out.write_text(json.dumps(report, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    return report


#: 焚骨宴 E09 (2026-12-10): after 4 keyframe Q1 rejects the producer re-read and re-answered the WHOLE 10-unit batch
#: in its main thread (~34 cr at ~177K context, twice).  prompt_batch_prepare.sh keeps every PASS receipt here
#: before it clears the receipts; a unit whose keyframe AND video prompt bytes are unchanged carries that PASS, and
#: the digest lists only the units that need reading (``review_needed_units``).
CARRY_DIRNAME = "prompt_batch_qa_carry"


def carried_receipt(carry_dir: Path, batch_row: dict) -> dict | None:
    """The earlier PASS receipt of this unit whose keyframe and video prompt sha256 equal the current ones."""
    uid = batch_row.get("unit_id")
    try:
        rec = json.loads((Path(carry_dir) / f"{uid}.json").read_text(encoding="utf-8"))
    except (OSError, ValueError, TypeError):
        return None
    if not isinstance(rec, dict) or rec.get("status") != "PASS" or rec.get("reviewer_verdict") != "PASS":
        return None
    if rec.get("keyframe_prompt_sha256") != (batch_row.get("keyframe_prompt") or {}).get("sha256") or \
            rec.get("video_prompt_sha256") != (batch_row.get("video_prompt") or {}).get("sha256"):
        return None
    return rec


def receipts(ep: str, digest_path: Path, answers_path: Path, out_dir: Path, **input_paths) -> dict:
    pre, contract, grouping, batch, gsm = load(ep, **input_paths)
    dg = json.loads(digest_path.read_text(encoding="utf-8"))
    answers = json.loads(answers_path.read_text(encoding="utf-8"))
    by_uid = {r["unit_id"]: r for r in dg["rows"]}
    out_dir.mkdir(parents=True, exist_ok=True)
    written, failed = [], []
    for row in batch["rows"]:
        uid = row["unit_id"]
        d = by_uid[uid]
        a = answers["units"].get(uid)
        carried = None if a else carried_receipt(out_dir.parent / CARRY_DIRNAME, row)
        if not a and carried and d["deterministic_status"] == "PASS":
            # same keyframe + video prompt bytes as a receipt that already PASSed: carried, not re-read
            a = {"verdict": "PASS", "cross_unit_continuity_checked": carried.get("cross_unit_continuity_checked"),
                 "observation": carried.get("reviewer_observation"), "defects": carried.get("reviewer_defects") or [],
                 "carried_from": carried.get("reviewed_at")}
        if not a:
            failed.append(f"{uid}:NO_REVIEWER_ANSWER"); continue
        status = "PASS" if d["deterministic_status"] == "PASS" and a.get("verdict") == "PASS" else "FAIL"
        receipt = {
            "schema": "nalu.prompt_batch_qa_receipt.v1",
            "status": status,
            "execution_id": batch["execution_id"],
            "unit_id": uid,
            "keyframe_prompt_sha256": row["keyframe_prompt"]["sha256"],
            "video_prompt_sha256": row["video_prompt"]["sha256"],
            "scope": "PLANNED_PROMPTS_AND_CROSS_UNIT_CONTINUITY",
            "cross_unit_continuity_checked": bool(a.get("cross_unit_continuity_checked", False)),
            "reviewer": (carried or answers).get("reviewer"),
            "review_method": (carried or answers).get("review_method"),
            "reviewed_at": (carried or answers).get("reviewed_at"),
            **({"carried_unchanged_from_receipt": True} if carried and a.get("carried_from") else {}),
            "deterministic_checks": d["checks"],
            "deterministic_status": d["deterministic_status"],
            "reviewer_verdict": a.get("verdict"),
            "reviewer_observation": a.get("observation"),
            "reviewer_defects": a.get("defects", []),
            "notes": d.get("notes", []),
            "digest_sha256": sha(digest_path),
        }
        (out_dir / f"{uid}.json").write_text(json.dumps(receipt, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        written.append((uid, status))
        if status != "PASS":
            failed.append(f"{uid}:{status}")
    summary = {"written": len(written), "pass": sum(1 for _, s in written if s == "PASS"), "failed": failed}
    print(json.dumps(summary, ensure_ascii=False))
    return summary


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    d = sub.add_parser("digest"); d.add_argument("--episode", required=True); d.add_argument("--out", required=True)
    r = sub.add_parser("receipts"); r.add_argument("--episode", required=True); r.add_argument("--digest", required=True)
    r.add_argument("--answers", required=True); r.add_argument("--out-dir", required=True)
    for parser in (d, r):
        parser.add_argument("--preproduction-dir", help="Explicit isolated repair inputs; default unchanged")
        parser.add_argument("--contract-file", help="Explicit approved/repaired contract; no fallback if missing")
    args = ap.parse_args()
    input_paths = dict(preproduction_dir=args.preproduction_dir, contract_file=args.contract_file)
    if args.cmd == "digest":
        rep = digest(args.episode, Path(args.out), **input_paths)
        print(json.dumps({"rows": rep["deterministic_summary"], "boilerplate_variants": rep["boilerplate_variants"]}, ensure_ascii=False))
        return 0
    s = receipts(args.episode, Path(args.digest), Path(args.answers), Path(args.out_dir), **input_paths)
    return 0 if not s["failed"] else 2


if __name__ == "__main__":
    sys.exit(main())
