#!/usr/bin/env python3
"""Compile the Giggle IMAGE manifest for one episode's per-shot keyframes.

This tool is generic over episodes.  It reads only locked stage-1/stage-2
preproduction artefacts plus the project asset library, applies the
`SEMANTIC_NOVELTY_ONLY_WITH_CROSS_EPISODE_REUSE` keyframe policy
(`tools/production_efficiency_contract.py`), and emits a manifest in the exact
schema `tools/submit_giggle_image_manifest.py` consumes.

Discipline enforced here (never relaxed):

* A keyframe represents ``entry_state`` only.  ``completion_state`` is stripped
  from ``source_shot_contract`` before it is written, is never rendered into a
  prompt, and the extend-words 持续/保持/连续 are rejected anywhere in the
  compiled prompt (`tools/keyframe_entry_state_gate.py`).
* ``resolution_order`` is written verbatim as
  ``["EPISODE_GLOBAL_SPACE_MAP","GLOBAL_SPACE_MAP","SHOT_SUBSPACE_LAYOUT","CHARACTER_PROP_BLOCKING"]``
  and ``reference_bindings`` are ordered
  episode map -> place map -> subspace -> scene -> character -> prop
  (`tools/global_space_layout_gate.py`).
* ``global_space_map_gate_required`` is always ``true`` for a shot-keyframe
  batch.
* Nothing is fabricated.  An identity/prop plate that does not exist yet is
  written as a PENDING binding with the exact awaited file path, and the report
  lists what is awaited per task.  Precheck then FAILS on those tasks, which is
  the honest state of the pipeline, not a tool bug.

The tool never POSTs.  It can invoke the submitter's ``--precheck-only`` mode,
which the submitter runs before its own API-key guard, so no key is needed and
no credit can be spent.
"""

from __future__ import annotations

import sys as _sys, pathlib as _pathlib
_sys.path.insert(0, str(_pathlib.Path(__file__).resolve().parents[0]))  # nalu_paths lives in tools/
import nalu_paths as _np  # portable ENGINE_ROOT / RUNTIME_ROOT / VENV_PYTHON (env or auto-detect)
_sys.path.insert(0, str(_np.ENGINE_ROOT))  # for tools.* imports
from tools.image_model_policy import ACTIVE_IMAGE_MODEL  # noqa: E402  (Roger 2026-10-30 seq=54)
from tools import plain_props_policy as _plain_props  # noqa: E402  SD-TEST-1 plain props (ROAN jobs)
from tools import steady_take as _take  # noqa: E402  STEADY_TAKE_V1: who is on which side of the frame
import studio_asset_resolve as _studio  # noqa: E402  studio asset library: recorded sha256 -> local original
import render_style as _render_style  # noqa: E402  per-series live_action | anime
import action_kinds as _action_kinds  # noqa: E402  ACTION_KINDS_V1 (Mac line L03 E01, owner 2026-12-08)
import likeness_guard as _likeness  # noqa: E402  LIKENESS_GUARD_V1 (Mac line L03 E01, owner 2026-12-08)
import argparse
import hashlib
import json
import os
import re
import subprocess
import sys
import tempfile
from copy import deepcopy
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

try:
    from role_semantic_prompt_gate import role_semantic_prompt_block
    from image_model_adapter import compile_labeled_flat_identity_transport
    from provider_scope_projection import build_provider_scope_projection
    from lighting_participant_scope import scoped_lighting_line
    import provider_reference_exclusions as _pre
except ModuleNotFoundError:  # Imported as a package in tests
    from tools.role_semantic_prompt_gate import role_semantic_prompt_block
    from tools.image_model_adapter import compile_labeled_flat_identity_transport
    from tools.provider_scope_projection import build_provider_scope_projection
    from tools.lighting_participant_scope import scoped_lighting_line
    from tools import provider_reference_exclusions as _pre

SCHEMA_MANIFEST = "qingshan.giggle_image_batch_manifest.v2"
SCHEMA_REPORT = "nalu.keyframe_manifest_build_report.v1"
RESOLUTION_ORDER = [
    "EPISODE_GLOBAL_SPACE_MAP",
    "GLOBAL_SPACE_MAP",
    "SHOT_SUBSPACE_LAYOUT",
    "CHARACTER_PROP_BLOCKING",
]
#: Roger 2026-09-18 (identity chain ②): the FACE reference leads the sequence — the front neutral
#: headshot plate is the only plate whose face is large enough to lock identity (a 1440x2560 full
#: body plate gives the model a ~150 px face).  The full-body plate follows as a wardrobe reference.
#: The engine's SCENE-AUTHORITY-LOCK gate (global_space_layout_gate.py:409-416) pins episode map < place map <
#: subspace layout and refuses any character/prop binding BEFORE the subspace layout, so the face plate takes
#: the first position the gate allows: 4th, ahead of the scene plate, the full-body plate and every prop.
BINDING_ROLE_ORDER = [
    "episode_global_space_map",
    "global_space_map",
    "subspace_layout",
    "character",
    "scene",
    "character_wardrobe",
    "prop",
]
CHARACTER_FACE_VIEW = "FRONT_NEUTRAL_HEADSHOT"
CHARACTER_WARDROBE_VIEW = "FULL_BODY_STANDING"
#: Roger 2026-09-18 (②): space maps + scene + props together <= 5 so the face signal is not diluted;
#: dropped in this order until the cap holds.  Total references <= 9 (provider limit).
NON_CHARACTER_REFERENCE_MAX = 5
#: The engine's SCENE-AUTHORITY-LOCK gate (global_space_layout_gate) demands exactly one episode map, one place
#: map and one subspace layout per task, so only props can be dropped to hold the cap (E06 precheck, 2026-09-18).
NON_CHARACTER_DROP_ORDER: list[str] = []   # nothing is dropped (see cap_non_character_bindings)
REFERENCE_TOTAL_MAX = 9
FORBIDDEN_EXTEND_WORDS = ("持续", "保持", "连续")
NOVELTY_CLASSES = (
    "NEW_CHARACTER_IDENTITY",
    "NEW_LOCATION_OR_SUBSPACE",
    "NEW_WARDROBE_STATE",
    "NON_INTERPOLABLE_PROP_OR_BODY_STATE",
    "TRANSITION_CRITICAL_TERMINAL_STATE",
    "ENTRY_STATE_DIFFERS_FROM_SETUP_OWNER",
)
# POSSESSION / CONTACT / INTEGRITY entry codes describe who holds what, what
# touches what, and whether an object is whole.  None of those can be reached by
# interpolating a reused still, so an entry state carrying them is by definition
# not interpolable from another shot's keyframe.
NON_INTERPOLABLE_DIMENSIONS = {"POSSESSION", "CONTACT", "INTEGRITY"}
PENDING_SHA_SENTINEL = "PENDING_SHA256_UNTIL_IDENTITY_CARD_EXISTS"
DEFAULT_ENGINE_ROOT = Path(f"{_np.ENGINE_ROOT}")
#: K070 KEYFRAME_CAMERA_NOTE_SCOPE (E10 S5 Q1, 2026-09-29): the inherited angle label lists the
#: shot_size／camera of EVERY shot bound to that angle (extend_global_space_map.annotate_existing_cameras),
#: so quoting it as 机位说明 leaked other shots' actions / prop states / people into this still
#: (E10-S03-03 木盒, E10-S10-01 捂嘴, E10-S05-01 掀开的木盒+秦铭的脸).  From active_from_episode on,
#: the line carries only this angle's geometry + this shot's own camera text.  Env override exists
#: for offline regression only.
CAMERA_NOTE_POLICY_PATH = Path(
    os.environ.get("NALU_KEYFRAME_CAMERA_NOTE_POLICY")
    or DEFAULT_ENGINE_ROOT / "configs" / "KEYFRAME_CAMERA_NOTE_SCOPE_V1.json"
)
CAMERA_NOTE_POLICY_SCHEMA = "nalu.keyframe_camera_note_scope.v1"
#: Roger 2026-10-17 + codex review: the K059 wardrobe drop is a WORK-scoped, explicitly
#: declared decision, never an episode-number rule.  An undeclared work, a missing policy
#: file or an unresolvable work keeps every reference and its order exactly as authored.
#: Env override exists for offline regression only.
WARDROBE_POLICY_PATH = Path(
    os.environ.get("NALU_KEYFRAME_WARDROBE_POLICY")
    or DEFAULT_ENGINE_ROOT / "configs" / "KEYFRAME_WARDROBE_REFERENCE_POLICY_V1.json"
)
WARDROBE_POLICY_SCHEMA = "nalu.keyframe_wardrobe_reference_policy.v1"


# --------------------------------------------------------------------------- #
# small helpers
# --------------------------------------------------------------------------- #

def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def sha256_text(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def load_json(path: Path) -> dict[str, Any]:
    return json.loads(path.read_text(encoding="utf-8"))


def atomic_json(path: Path, payload: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(
        mode="w", encoding="utf-8", dir=path.parent,
        prefix=f".{path.name}.", suffix=".part", delete=False,
    ) as handle:
        json.dump(payload, handle, ensure_ascii=False, indent=2)
        handle.write("\n")
        handle.flush()
        os.fsync(handle.fileno())
        temporary = Path(handle.name)
    os.replace(temporary, path)


def awaited_identity_path(awaited_asset_dir: Path, category: str, asset_id: str) -> str:
    """Return the deterministic stage-3(a) awaited artifact path.

    Pending bindings must name the exact JSON registration file that the
    identity/asset-library stage is expected to create; they are not media
    placeholders and must remain unresolved until a real locked artifact is
    registered.
    """
    return str((awaited_asset_dir / category / f"{asset_id}.json").resolve())


def engine_relative(path: Path, engine_root: Path) -> str:
    """Return an engine-relative path when possible.

    The engine's gates and the submitter resolve relative paths against the
    engine repository root, and the space-map authority stores its media that
    way.  Bindings must reproduce those strings byte for byte.
    """
    try:
        return str(path.resolve().relative_to(engine_root.resolve()))
    except ValueError:
        return str(path.resolve())


def episode_ordinal(value: str) -> int | None:
    match = re.match(r"E(\d+)", str(value or "").upper())
    return int(match.group(1)) if match else None


def stable_unique(values: list[str]) -> list[str]:
    return list(dict.fromkeys(values))


_CAMERA_NOTE_POLICY_CACHE: dict[str, dict[str, Any]] = {}


def load_camera_note_policy(path: Path | None = None) -> dict[str, Any]:
    """KEYFRAME_CAMERA_NOTE_SCOPE policy; a missing file keeps the legacy angle-label note."""
    target = Path(path or CAMERA_NOTE_POLICY_PATH)
    key = str(target)
    if key not in _CAMERA_NOTE_POLICY_CACHE:
        data: dict[str, Any] = {}
        if target.is_file():
            data = json.loads(target.read_text(encoding="utf-8"))
            if data.get("schema") != CAMERA_NOTE_POLICY_SCHEMA:
                raise ValueError(f"KEYFRAME_CAMERA_NOTE_SCOPE_SCHEMA_INVALID:{target}")
        _CAMERA_NOTE_POLICY_CACHE[key] = data
    return _CAMERA_NOTE_POLICY_CACHE[key]


def camera_note_scoped(episode: str, policy: dict[str, Any] | None = None) -> bool:
    policy = load_camera_note_policy() if policy is None else policy
    start = policy.get("active_from_episode")
    number = episode_ordinal(episode)
    return bool(policy) and start is not None and number is not None and number >= int(start)


CAMERA_NOTE_DECISION_SCHEMA = "nalu.keyframe_camera_note_scope_decision.v1"


def camera_note_decision(episode: str, preproduction_dir: Path, keyframe_dir: Path,
                         policy: dict[str, Any] | None = None, *, record: bool = True) -> dict[str, Any]:
    """Sticky per-episode K070 decision (owner 2026-11-23: active from E01).

    An episode below the former start (``in_flight_exemption.legacy_active_from_episode``) that
    already has generated keyframes keeps the legacy angle label, so paid keyframes stay bound to
    byte-identical prompts.  The first decision taken while the policy is active is recorded in
    the preproduction dir and reused, so a fresh episode's later redo builds stay scoped.
    """
    policy = load_camera_note_policy() if policy is None else policy
    if not camera_note_scoped(episode, policy):
        return {"scoped": False, "reason": "POLICY_INACTIVE", "recorded": False}
    path = Path(preproduction_dir) / f"{episode}_KEYFRAME_CAMERA_NOTE_SCOPE_DECISION.json"
    if path.is_file():
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            data = {}
        if data.get("schema") == CAMERA_NOTE_DECISION_SCHEMA and isinstance(data.get("scoped"), bool):
            return {"scoped": data["scoped"], "reason": str(data.get("reason") or ""), "recorded": True}
    legacy = (policy.get("in_flight_exemption") or {}).get("legacy_active_from_episode")
    number = episode_ordinal(episode)
    prior = (legacy is not None and number is not None and number < int(legacy)
             and Path(keyframe_dir).is_dir() and any(Path(keyframe_dir).glob("*-keyframe-v*.png")))
    decision = ({"scoped": False, "reason": "IN_FLIGHT_KEYFRAMES_PREDATE_ACTIVATION"} if prior
                else {"scoped": True, "reason": "POLICY_ACTIVE"})
    if record and Path(preproduction_dir).is_dir():
        path.write_text(json.dumps({"schema": CAMERA_NOTE_DECISION_SCHEMA, "episode": episode,
                                    "active_from_episode": policy.get("active_from_episode"), **decision},
                                   ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return {**decision, "recorded": bool(record and Path(preproduction_dir).is_dir())}


def episode_camera_note_scoped(inputs: Any) -> bool:
    """The main() decision when present; otherwise the plain episode gate (library / test callers)."""
    decision = getattr(inputs, "camera_note_scope", None)
    if isinstance(decision, dict):
        return bool(decision.get("scoped"))
    return camera_note_scoped(inputs.episode)


# E12 2026-10-31: the image model drew Qinming bearded (S02-02), Xuyueping young and clean-shaven (S04-01)
# and Fengyian slim (S14-02) from headshots alone -- the keyframe prompt never stated age / beard / build,
# and H3 then copied those faces.  A contract character's ``appearance_anchor_en`` (the same fixed look the
# H3 prompt states) becomes an 【外貌锁】 line.
# SAYS_WHO_V1 (ROAN "Everyday finds" E03, 2026-12-17): every episode, and without an anchor from the contract's own sex,
# age and looks.  A woman the script calls "the lead" stood in the prompt without a word saying she is a woman; all nine
# references were sent, her face among them, and gpt-image-2.6 drew a bearded man in her clothes.  Only an episode that
# asks for it keeps the old prompt (APPEARANCE_LOCK_OFF).
APPEARANCE_LOCK_OFF: set[str] = set()


def appearance_lock_active(episode: str, shot_id: str) -> bool:
    return str(episode) not in APPEARANCE_LOCK_OFF


_SEX_ZH = {"female": ("女性", "woman"), "f": ("女性", "woman"), "woman": ("女性", "woman"), "女": ("女性", "woman"),
           "male": ("男性", "man"), "m": ("男性", "man"), "man": ("男性", "man"), "男": ("男性", "man")}


def person_words(row: dict[str, Any]) -> str:
    """「47岁女性 (a 47-year-old woman)」 from the contract's sex and age; '' when the sex is not stated."""
    sex = _SEX_ZH.get(str(row.get("gender") or row.get("sex") or "").strip().lower())
    if not sex:
        return ""
    age = re.fullmatch(r"\s*(\d{1,3})\s*", str(row.get("apparent_age_range") or row.get("age") or ""))
    return f"{age[1]}岁{sex[0]} (a {age[1]}-year-old {sex[1]})" if age else f"{sex[0]} (a {sex[1]})"


def appearance_lock_lines(contract: dict[str, Any], character_ids: list[str]) -> list[str]:
    rows = {str(r.get("character_id") or r.get("entity_id") or ""): r
            for r in contract.get("character_entities") or [] if isinstance(r, dict)}
    lines = []
    for cid in character_ids:
        row = rows.get(cid) or {}
        anchor = str(row.get("appearance_anchor_en") or row.get("appearance_ch1") or "").strip().rstrip("。.")
        who = person_words(row)
        if anchor or who:
            lines.append(f"- {row.get('canonical_name') or cid}（{cid}）：" + "；".join(x for x in (who, anchor) if x))
    return lines


_WARDROBE_POLICY_CACHE: dict[str, dict[str, Any]] = {}


def load_wardrobe_policy(path: Path | None = None) -> dict[str, Any]:
    """KEYFRAME_WARDROBE_REFERENCE policy; a missing file means no work has opted in."""
    target = Path(path or WARDROBE_POLICY_PATH)
    key = str(target)
    if key not in _WARDROBE_POLICY_CACHE:
        data: dict[str, Any] = {}
        if target.is_file():
            data = json.loads(target.read_text(encoding="utf-8"))
            if data.get("schema") != WARDROBE_POLICY_SCHEMA:
                raise ValueError(f"KEYFRAME_WARDROBE_POLICY_SCHEMA_INVALID:{target}")
        _WARDROBE_POLICY_CACHE[key] = data
    return _WARDROBE_POLICY_CACHE[key]


def wardrobe_reference_decision(work_id: str | None, policy: dict[str, Any] | None = None,
                                episode: str | None = None) -> dict[str, Any]:
    """Whether the declared work opted into dropping character_wardrobe references.

    Returns ``{"drop": bool, "scope": str|None, "reason": str}``.  The outcomes are kept
    distinct on purpose (codex review 2026-10-17): the work is declared and opted in (and the
    episode is at/after the scope's ``active_from_episode``), the work is declared but opted
    out, the episode predates activation, or the work is unresolved / undeclared.  Only the
    first touches the reference array; every other reason leaves it exactly as authored.
    """
    policy = load_wardrobe_policy() if policy is None else policy
    work = str(work_id or "").strip()
    if not policy:
        return {"drop": False, "scope": None, "reason": "WARDROBE_POLICY_FILE_ABSENT"}
    if not work:
        return {"drop": False, "scope": None, "reason": "WARDROBE_POLICY_SCOPE_UNRESOLVED"}
    scope = (policy.get("scopes") or {}).get(work)
    if not isinstance(scope, dict):
        return {"drop": False, "scope": work, "reason": "WARDROBE_POLICY_SCOPE_UNDECLARED"}
    enabled = scope.get("drop_wardrobe_references")
    if enabled is not True:
        return {"drop": False, "scope": work, "reason": "WARDROBE_POLICY_SCOPE_OPTED_OUT"}
    start = scope.get("active_from_episode")
    if start is not None:
        number = episode_ordinal(episode or "")
        if number is None:
            return {"drop": False, "scope": work, "reason": "WARDROBE_POLICY_EPISODE_UNRESOLVED"}
        if number < int(start):
            return {"drop": False, "scope": work, "reason": f"WARDROBE_POLICY_BEFORE_ACTIVATION:E{int(start):02d}"}
    return {"drop": True, "scope": work, "reason": str(scope.get("failure_code") or "WARDROBE_DROPPED_BY_WORK_POLICY")}


def own_camera_text(spec_camera: Any, shot_size: Any) -> str:
    """This shot's authored camera text, without the machine「；机位 …」suffix."""
    text = str(spec_camera or "").strip()
    text = re.split(r"[；;]\s*机位\s", text, maxsplit=1)[0].strip()
    return text or str(shot_size or "").strip() or "无"


def scoped_camera_note(sp_task: dict[str, Any], subspace: dict[str, Any], shot: dict[str, Any],
                       spec: dict[str, Any], policy: dict[str, Any] | None = None) -> str:
    """Geometry of this angle + this shot's own camera text; never another shot's label."""
    policy = load_camera_note_policy() if policy is None else policy
    template = str(policy.get("note_template") or (
        "机位说明：机位 {angle_id}｜位置 {camera_position}｜朝向 {camera_facing}｜轴线 {axis_id}"
        "｜银幕方向 {screen_direction}｜景别 {shot_size}；本镜：{own_camera}"))
    return template.format(
        angle_id=sp_task.get("angle_id") or subspace.get("angle_id"),
        camera_position=subspace.get("camera_position"),
        camera_facing=subspace.get("camera_facing"),
        axis_id=subspace.get("axis_id"),
        screen_direction=subspace.get("screen_direction"),
        shot_size=shot.get("shot_size"),
        own_camera=own_camera_text(spec.get("camera"), shot.get("shot_size")),
    )


def join(values: list[str] | None, separator: str = "、", empty: str = "无") -> str:
    rows = [str(value).strip() for value in (values or []) if str(value).strip()]
    return separator.join(rows) if rows else empty


# --------------------------------------------------------------------------- #
# inputs
# --------------------------------------------------------------------------- #

class Inputs:
    """Locked preproduction artefacts for one episode."""

    def __init__(self, episode: str, preproduction_dir: Path, contract_path: Path,
                 asset_library_path: Path, engine_root: Path,
                 awaited_asset_dir: Path | None = None) -> None:
        self.episode = episode
        self.dir = preproduction_dir
        self.engine_root = engine_root
        self.contract_path = contract_path
        self.contract = load_json(contract_path)
        self.contract_sha256 = sha256_file(contract_path)
        self.asset_library_path = asset_library_path
        self.asset_library = load_json(asset_library_path)
        # Where stage 3(a) is expected to write the plates this batch is waiting
        # for.  Explicit, so a library compiled into a reports/ folder does not
        # silently relocate the awaited paths.
        self.awaited_asset_dir = (awaited_asset_dir or (asset_library_path.parent / "asset_library")).resolve()

        self.subspace_plan_path = self._require(f"{episode}_SUBSPACE_SHOT_PLAN_LOCKED_V1.json")
        self.authority_path = self._require(
            f"{episode}_EPISODE_GLOBAL_SPACE_MAP_AUTHORITY_LOCKED_V1.json"
        )
        self.seedance_path = self._require(f"{episode}_EDITORIAL_SEEDANCE_MANIFEST_V1.json")
        self.anchor_plan_path = self._require(f"{episode}_VIDEO_UNIT_ANCHOR_PLAN_V1.json")
        self.grouping_plan_path = self._require(f"{episode}_VIDEO_UNIT_GROUPING_PLAN_V1.json")
        self.gate_bundle_path = self._require(f"{episode}_MACHINE_GATE_REPORTS_V1.json")

        self.subspace_plan = load_json(self.subspace_plan_path)
        self.authority = load_json(self.authority_path)
        self.seedance = load_json(self.seedance_path)
        self.anchor_plan = load_json(self.anchor_plan_path)
        self.grouping_plan = load_json(self.grouping_plan_path)
        self.gate_bundle = load_json(self.gate_bundle_path)

        self.visual_culture = self.contract.get("visual_culture_contract") or {}
        # render_style (render_style.py): an anime series' prompts say 2D anime, never 实拍 / 真实材质
        self.render_style = _render_style.resolve_runtime(episode, contract=self.contract)
        # keyframes are the H3 start frames: shot in the episode's aspect (16:9 landscape series, 2026-12-02)
        self.aspect_ratio = _render_style.episode_aspect(episode)
        # the anime-family look (jp_tv_anime | us_tv_cartoon): contract -> brief -> qingshan.json
        self.anime_look = (_render_style.resolve_look_runtime(episode, contract=self.contract)
                           if self.render_style == _render_style.ANIME else None)
        if self.render_style == _render_style.ANIME:
            self.visual_culture = _render_style.stamp(self.visual_culture, self.render_style, self.anime_look)
        # v4 adapters encode the authored visual-culture lock by the complete
        # profile fields and do not repeat a redundant ``status`` key.  Accept
        # that canonical shape while still requiring every lock-bearing field;
        # incomplete/ambiguous contracts remain blocked.
        visual_v4_complete = all(self.visual_culture.get(key) for key in (
            "profile_id", "production_design", "forbidden_influences",
            "palette_system", "story_world", "image_texture",
        ))
        if self.visual_culture.get("status") != "LOCKED" and not visual_v4_complete:
            raise ValueError("visual_culture_contract is not LOCKED; refusing to compile prompts")
        if self.authority.get("status") != "LOCKED":
            raise ValueError("episode global space map authority is not LOCKED")

        self.shots: dict[str, dict[str, Any]] = {
            str(row["shot_id"]): row for row in self.seedance.get("shots") or []
        }
        self.subspace_tasks: dict[str, dict[str, Any]] = {
            str(row["unit_id"]): row for row in self.subspace_plan.get("tasks") or []
        }
        self.wardrobe_bible = self.seedance.get("wardrobe_bible") or {}
        self.wardrobe_by_character: dict[str, dict[str, Any]] = {
            str(row.get("character_id")): row
            for row in self.wardrobe_bible.get("characters") or []
            if row.get("character_id")
        }
        self.unit_by_shot: dict[str, dict[str, Any]] = {}
        for unit in self.grouping_plan.get("units") or []:
            for shot_id in unit.get("editorial_shot_ids") or []:
                self.unit_by_shot[str(shot_id)] = unit
        self.anchor_unit_by_shot: dict[str, dict[str, Any]] = {}
        for unit in self.anchor_plan.get("units") or []:
            keys = unit.get("reference_image_task_keys") or []
            if keys:
                self.anchor_unit_by_shot[str(keys[0])] = unit
        self.planned_anchor_shots: list[str] = [
            name.replace("-keyframe-v1.png", "")
            for name in self.anchor_plan.get("expected_keyframe_filenames_for_planned_anchors") or []
        ]
        self.place_maps: dict[str, dict[str, Any]] = {
            str(row.get("global_space_map_id")): row
            for row in self.authority.get("space_maps") or []
        }

    def _require(self, name: str) -> Path:
        path = self.dir / name
        if not path.is_file():
            raise FileNotFoundError(f"required preproduction artefact is missing: {path}")
        return path

    def gate_report_refs(self) -> list[str]:
        rows: list[str] = []
        for row in self.gate_bundle.get("reports") or []:
            value = str(row.get("path") or "")
            if not value:
                continue
            path = Path(value)
            resolved = path if path.is_absolute() else self.engine_root / path
            if not resolved.is_file():
                raise FileNotFoundError(f"machine gate report is missing: {resolved}")
            report = load_json(resolved)
            if report.get("status") != "PASS":
                raise ValueError(f"machine gate report is not PASS: {resolved}")
            rows.append(value)
        if not rows:
            raise ValueError("no PASS machine gate reports available for this batch")
        return rows

    def scene_authority_gate_ref(self) -> str:
        for row in self.gate_bundle.get("reports") or []:
            if row.get("gate_id") == "SCENE-AUTHORITY-LOCK":
                return str(row.get("path"))
        raise ValueError("SCENE-AUTHORITY-LOCK report is not registered in the gate bundle")


# --------------------------------------------------------------------------- #
# keyframe decision (semantic-novelty policy)
# --------------------------------------------------------------------------- #

def camera_setup_key(shot: dict[str, Any]) -> tuple[str, str, str, str]:
    return (
        str(shot.get("global_space_map_id")),
        str(shot.get("room_id")),
        str(shot.get("zone_id")),
        str(shot.get("angle_id")),
    )


def decide_keyframes(inputs: Inputs) -> list[dict[str, Any]]:
    """Return one decision row per editorial shot, in shot order.

    Policy source: production_efficiency_contract.keyframe_policy
    (`SEMANTIC_NOVELTY_ONLY_WITH_CROSS_EPISODE_REUSE`,
    `one_keyframe_per_editorial_shot_forbidden: true`).  A shot only earns a new
    paid image when it introduces at least one of the five declared novelty
    classes.  Everything else reuses admitted bytes.
    """
    planned = set(inputs.planned_anchor_shots)
    seen_characters: set[str] = set()
    seen_wardrobe: set[str] = set()
    setup_owner: dict[tuple[str, str, str, str], str] = {}
    setup_owner_signature: dict[str, tuple[str, tuple[str, ...]]] = {}
    rows: list[dict[str, Any]] = []

    for shot_id, shot in inputs.shots.items():
        spec = shot.get("prompt_spec") or {}
        unit = inputs.unit_by_shot.get(shot_id) or {}
        anchor_unit = inputs.anchor_unit_by_shot.get(shot_id)
        cast_ids = [str(row.get("character_id")) for row in spec.get("cast") or [] if row.get("character_id")]
        prop_ids = [str(row.get("prop_id")) for row in spec.get("props") or [] if row.get("prop_id")]
        wardrobe_keys = [
            str((inputs.wardrobe_by_character.get(cid) or {}).get("continuity_key") or f"WARDROBE-UNDECLARED:{cid}")
            for cid in cast_ids
        ]
        setup = camera_setup_key(shot)
        dimensions = list((spec.get("action") or {}).get("state_delta_dimensions") or [])

        row: dict[str, Any] = {
            "shot_id": shot_id,
            "scene_id": str(shot.get("scene_id")),
            "video_unit_id": str(unit.get("unit_id") or ""),
            "unit_editorial_shot_ids": list(unit.get("editorial_shot_ids") or []),
            "camera_setup": {
                "global_space_map_id": setup[0], "room_id": setup[1],
                "zone_id": setup[2], "angle_id": setup[3],
            },
            "subspace_id": str(shot.get("subspace_id")),
            "shot_size": str(shot.get("shot_size")),
            "cast": cast_ids,
            "props": prop_ids,
            "wardrobe_continuity_keys": wardrobe_keys,
            "state_delta_dimensions": dimensions,
            "entry_state": str(shot.get("entry_state") or ""),
        }

        if shot_id not in planned:
            # The video-unit anchor plan carries this shot inside a longer unit,
            # so its opening frame is produced by the unit's own continuous
            # video, not by an independent paid still.
            row.update({
                "decision": "REUSE_NO_NEW_KEYFRAME",
                "reuse_mode": "INTRA_UNIT_CONTINUOUS_VIDEO_NO_SEPARATE_ANCHOR",
                "reuse_source": str(unit.get("unit_id") or ""),
                "novelty_classes": [],
                "policy_basis": "video_unit_anchor_plan.expected_keyframe_filenames_for_planned_anchors",
            })
            rows.append(row)
            continue

        boundary = (anchor_unit or {}).get("event_boundary_decision") or {}
        criteria = ((anchor_unit or {}).get("anchor_count_decision") or {}).get("criteria") or {}
        novelty: list[str] = []
        evidence: dict[str, Any] = {}

        new_characters = [cid for cid in cast_ids if cid not in seen_characters]
        if new_characters:
            novelty.append("NEW_CHARACTER_IDENTITY")
            evidence["NEW_CHARACTER_IDENTITY"] = new_characters

        if setup not in setup_owner:
            novelty.append("NEW_LOCATION_OR_SUBSPACE")
            evidence["NEW_LOCATION_OR_SUBSPACE"] = {
                "first_use_of_camera_setup": list(setup),
                "identity_or_space_reanchor": bool(criteria.get("identity_or_space_reanchor")),
            }

        new_wardrobe = [key for key in wardrobe_keys if key not in seen_wardrobe]
        if new_wardrobe:
            novelty.append("NEW_WARDROBE_STATE")
            evidence["NEW_WARDROBE_STATE"] = new_wardrobe

        non_interpolable = sorted(set(dimensions) & NON_INTERPOLABLE_DIMENSIONS)
        if non_interpolable or criteria.get("prop_ownership_transition") or criteria.get("non_interpolable_terminal_state"):
            novelty.append("NON_INTERPOLABLE_PROP_OR_BODY_STATE")
            evidence["NON_INTERPOLABLE_PROP_OR_BODY_STATE"] = {
                "entry_state_dimensions": non_interpolable,
                "prop_ownership_transition": bool(criteria.get("prop_ownership_transition")),
                "non_interpolable_terminal_state": bool(criteria.get("non_interpolable_terminal_state")),
            }

        if str(boundary.get("boundary_class") or "") == "NEW_EVENT_ANCHOR":
            novelty.append("TRANSITION_CRITICAL_TERMINAL_STATE")
            evidence["TRANSITION_CRITICAL_TERMINAL_STATE"] = {
                "boundary_class": boundary.get("boundary_class"),
                "opening_source": boundary.get("opening_source"),
            }

        # E04 (2026-09-15): a keyframe IS the shot's entry state by contract; reusing the setup owner's
        # frame is only exact when the owner shows the same entry state with the same cast.  Same
        # camera angle alone produced byte-copies with the wrong people/state (S04-04, S08-03, S10-04, S11-02).
        owner_shot = setup_owner.get(setup)
        owner_sig = setup_owner_signature.get(setup)
        this_sig = (str(row.get("entry_state") or ""), tuple(sorted(cast_ids)))
        if not novelty and owner_shot and owner_sig != this_sig:
            novelty.append("ENTRY_STATE_DIFFERS_FROM_SETUP_OWNER")
            evidence["ENTRY_STATE_DIFFERS_FROM_SETUP_OWNER"] = {"setup_owner": owner_shot, "owner_entry_state": (owner_sig or ("", ()))[0][:80], "this_entry_state": this_sig[0][:80]}
        novelty = [name for name in NOVELTY_CLASSES if name in novelty]
        if novelty:
            row.update({
                "decision": "NEW_KEYFRAME",
                "reuse_mode": None,
                "reuse_source": None,
                "novelty_classes": novelty,
                "novelty_evidence": evidence,
                "policy_basis": "production_efficiency_contract.keyframe_policy.generate_new_only_for",
            })
            seen_characters.update(cast_ids)
            seen_wardrobe.update(wardrobe_keys)
            setup_owner.setdefault(setup, shot_id)
            setup_owner_signature.setdefault(setup, this_sig)
        else:
            source = setup_owner.get(setup)
            row.update({
                "decision": "REUSE_NO_NEW_KEYFRAME",
                "reuse_mode": "EXACT_SHA_REUSE_OF_EARLIER_KEYFRAME",
                "reuse_source": source,
                "novelty_classes": [],
                "policy_basis": "production_efficiency_contract.keyframe_policy.reuse_by_exact_sha",
                "reuse_materialization": (
                    "COPY_EXACT_SHA_BYTES_FROM_SOURCE_KEYFRAME_INTO_"
                    f"{shot_id}-keyframe-v1.png"
                ),
            })
        rows.append(row)
    return rows


# --------------------------------------------------------------------------- #
# reference bindings
# --------------------------------------------------------------------------- #

def _verify_media(path_value: str, sha_value: str, engine_root: Path, label: str) -> None:
    path = Path(path_value)
    resolved = path if path.is_absolute() else engine_root / path
    if not resolved.is_file():
        raise FileNotFoundError(f"{label}: locked media file is missing: {resolved}")
    actual = sha256_file(resolved)
    if actual != sha_value:
        raise ValueError(f"{label}: SHA mismatch for {resolved} (locked {sha_value}, actual {actual})")


def map_bindings(inputs: Inputs, shot_id: str, sp_task: dict[str, Any], gate_ref: str) -> list[dict[str, Any]]:
    authority = inputs.authority
    map_image = authority.get("map_image") or {}
    place = inputs.place_maps.get(str(sp_task.get("global_space_map_id"))) or {}
    layout_image = place.get("layout_image") or {}
    subspace = sp_task.get("subspace_layout") or {}
    subspace_image = subspace.get("reference_image") or {}
    note = "本地渲染的俯视拓扑图，只作空间几何与相对位置依据，不作外观或光线参考。"
    rows = [
        {
            "role": "episode_global_space_map",
            "entity_id": str(authority.get("episode_global_space_map_id")),
            "path": str(map_image.get("path")),
            "sha256": str(map_image.get("sha256")),
            "qa_status": str(map_image.get("qa_status")),
            "kind": str(map_image.get("kind")),
            "qa_report": gate_ref,
            "asset_origin": "EPISODE_NEW_ASSET",
            "binding_status": "BOUND_EXACT_SHA",
            "transport_note": note,
        },
        {
            "role": "global_space_map",
            "entity_id": str(sp_task.get("global_space_map_id")),
            "path": str(layout_image.get("path")),
            "sha256": str(layout_image.get("sha256")),
            "qa_status": str(layout_image.get("qa_status")),
            "kind": str(layout_image.get("kind")),
            "qa_report": gate_ref,
            "asset_origin": "EPISODE_NEW_ASSET",
            "binding_status": "BOUND_EXACT_SHA",
            "transport_note": note,
        },
        {
            "role": "subspace_layout",
            "entity_id": str(subspace.get("subspace_id")),
            "path": str(subspace_image.get("path")),
            "sha256": str(subspace_image.get("sha256")),
            "qa_status": str(subspace_image.get("qa_status")),
            "kind": str(subspace_image.get("kind")),
            "qa_report": gate_ref,
            "asset_origin": "EPISODE_NEW_ASSET",
            "binding_status": "BOUND_EXACT_SHA",
            "transport_note": note,
        },
    ]
    for row in rows:
        if row["qa_status"] != "PASS":
            raise ValueError(f"{shot_id}: {row['role']} media is not QA PASS")
        _verify_media(row["path"], row["sha256"], inputs.engine_root, f"{shot_id}:{row['role']}")
    return rows


def library_artifact(library: dict[str, Any], category: str, asset_id: str,
                     view: str | None = None) -> tuple[dict[str, Any] | None, dict[str, Any] | None]:
    """``view`` (e.g. FRONT_NEUTRAL_HEADSHOT) selects that plate by its artifact role/view; without it
    the historical choice (canonical, else the first artifact = full body) is kept."""
    asset = ((library.get("assets") or {}).get(category) or {}).get(asset_id)
    if not isinstance(asset, dict):
        return None, None
    artifacts = [row for row in asset.get("artifacts") or [] if isinstance(row, dict)]
    if not artifacts:
        return asset, None
    if view:
        wanted = [row for row in artifacts
                  if view in (str(row.get("role") or ""), str(row.get("view") or "")) or view in str(row.get("path") or "")]
        if wanted:
            return asset, wanted[0]
    canonical = [row for row in artifacts if str(row.get("role") or "").startswith("canonical")]
    return asset, (canonical[0] if canonical else artifacts[0])


def resolve_library_asset_id(
    library: dict[str, Any], category: str, requested_id: str, display_name: str,
    view: str | None = None,
) -> str:
    """Resolve v4 canonical IDs to the library's stable local IDs.

    The v4 contract legitimately uses IDs such as ``CHAR-E50-CHENJI`` while
    the migrated Qingshan asset library keys the same identity as ``chenji``.
    Match only on explicit library facts (asset_id/label/canonical name); never
    guess from prefixes or spelling.
    """
    rows = ((library.get("assets") or {}).get(category) or {})
    def has_usable_artifact(row: Any) -> bool:
        if not isinstance(row, dict):
            return False
        artifacts = [value for value in row.get("artifacts") or [] if isinstance(value, dict)]
        if not artifacts:
            return False
        if not view:
            return True
        return any(
            view in (
                str(value.get("role") or ""),
                str(value.get("view") or ""),
            ) or view in str(value.get("path") or "")
            for value in artifacts
        )
    if requested_id in rows and has_usable_artifact(rows[requested_id]):
        return requested_id
    wanted = str(display_name or "").strip()
    candidates: list[str] = []
    for key, row in rows.items():
        if not isinstance(row, dict):
            continue
        spec = row.get("specification") or {}
        explicit = {
            str(row.get("asset_id") or "").strip(),
            str(row.get("label") or "").strip(),
            str(spec.get("canonical_name") or "").strip(),
            str(spec.get("location_id") or "").strip(),
        }
        aliases = {str(value).strip() for value in (spec.get("aliases") or [])}
        if not has_usable_artifact(row):
            continue
        if requested_id in explicit or wanted in explicit or wanted in aliases:
            candidates.append(str(key))
        elif wanted and any(wanted in value or value in wanted for value in explicit | aliases if value):
            candidates.append(str(key))
    return candidates[0] if len(set(candidates)) == 1 else requested_id


def cap_non_character_bindings(rows: list[dict[str, Any]], *, limit: int = NON_CHARACTER_REFERENCE_MAX,
                               total_limit: int = REFERENCE_TOTAL_MAX,
                               optional_character_ids: set[str] | None = None,
                               wardrobe_decision: dict[str, Any] | None = None,
                               wardrobe_text_present: bool | None = None,
                               episode: str | None = None) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Roger 2026-09-18 ②: space maps + scene + props <= ``limit`` (5).  Face plates, episode/place/
    subspace maps and scene are never removed.

    K059 wardrobe drop (Roger 2026-10-17, codex review): a character_wardrobe plate is removed ONLY
    when ``wardrobe_decision["drop"]`` is True — that is a declared work opting in through
    KEYFRAME_WARDROBE_REFERENCE_POLICY — AND the substitute evidence is present
    (``wardrobe_text_present``: the prompt's 服装锁 text names this character's wardrobe).  Without
    both, the reference array and its order are returned exactly as authored.  ``episode`` is
    accepted for call-site compatibility and is not a decision input.
    """
    kept = list(rows)
    dropped: list[dict[str, Any]] = []
    optional_character_ids = optional_character_ids or set()
    decision = wardrobe_decision or {"drop": False, "scope": None, "reason": "WARDROBE_POLICY_NOT_CONSULTED"}

    if decision.get("drop") is True:
        if wardrobe_text_present is not True:
            # The policy allows exclusion but the substitute evidence is absent: keep the plate
            # and say why, instead of silently deleting a creative input.
            for r in kept:
                if str(r["role"]) == "character_wardrobe":
                    r.setdefault("policy_note", "WARDROBE_KEPT_SUBSTITUTE_EVIDENCE_ABSENT")
        else:
            for victim in [r for r in kept if str(r["role"]) == "character_wardrobe"]:
                kept.remove(victim)
                dropped.append({**victim, "dropped_reason": f"WARDROBE_DROPPED_BY_WORK_POLICY:{decision.get('scope')}:{decision.get('reason')}"})

    # Check non-character (excluding any wardrobe already dropped) <= limit
    non_char_strict = [r for r in kept if str(r["role"]) not in ("character", "character_reference")]
    if len(non_char_strict) > limit:
        for r in non_char_strict[limit:]:
            dropped.append({**r, "dropped_reason": f"OVER_CAP_NOT_DROPPED_GATE_MANDATORY_{limit}"})
    # Multiple semantic authorities can share one provider file (for example,
    # a subspace layout also serving as the scene reference). Keep every
    # binding, but count the same paths as the transport compiler does.
    def transport_count(bindings: list[dict[str, Any]]) -> int:
        return len(dict.fromkeys(str(row.get("path") or "") for row in bindings))

    while transport_count(kept) > total_limit:
        victims = [r for r in kept if str(r["role"]) == "character_wardrobe"]
        if not victims:
            victims = [r for r in kept if str(r["role"]) == "character"
                       and str(r.get("entity_id") or "") in optional_character_ids]
        if not victims:
            break
        victim = victims[-1]
        kept.remove(victim)
        reason = (f"REFERENCE_TOTAL_MAX_{total_limit}_OPTIONAL_BACKGROUND_IDENTITY"
                  if victim.get("role") == "character" else f"REFERENCE_TOTAL_MAX_{total_limit}")
        dropped.append({**victim, "dropped_reason": reason})
    return kept, dropped


def entity_binding(
    inputs: Inputs, role: str, category: str, asset_id: str, display_name: str, kind: str,
    view: str | None = None,
) -> dict[str, Any]:
    contract_asset_id = asset_id
    library_asset_id = resolve_library_asset_id(
        inputs.asset_library, category, contract_asset_id, display_name, view,
    )
    asset, artifact = library_artifact(inputs.asset_library, category, library_asset_id, view)
    if role == 'character' and asset:
        from tools.original_identity_authority import original_reference
        original = original_reference(asset)
        if original:
            artifact = original
            view = 'APPROVED_SOURCE_CARD'
    library_ref = engine_relative(inputs.asset_library_path, inputs.engine_root)
    qa_status = str(((asset or {}).get("qa") or {}).get("status") or "PENDING")
    if artifact:
        path_value = str(artifact.get("path") or "")
        resolved = Path(path_value)
        resolved = resolved if resolved.is_absolute() else inputs.engine_root / resolved
        declared = str(artifact.get("sha256") or "")
        studio_from = None
        if path_value and declared and not (resolved.is_file() and sha256_file(resolved) == declared):
            # studio asset library (S5): the recorded path no longer verifies; use a copy of the library original
            # with the SAME sha256 (the binding, the digest and the review all keep binding the recorded sha)
            studio_path = _studio.resolve(resolved, declared)
            if studio_path is not None:
                studio_from = {"recorded_path_name": resolved.name, "sha256": declared}
                path_value, resolved = str(studio_path), Path(studio_path)
        if path_value and resolved.is_file() and declared and sha256_file(resolved) == declared:
            return {
                "role": role,
                "entity_id": contract_asset_id,
                "library_asset_id": library_asset_id,
                "entity_name": display_name,
                "path": path_value,
                "sha256": declared,
                "qa_status": qa_status,
                "kind": kind,
                "view": view or str(artifact.get("role") or artifact.get("view") or ""),
                "qa_report": library_ref,
                "asset_origin": "EPISODE_NEW_ASSET",
                "binding_status": "BOUND_EXACT_SHA",
                "asset_library_status": str((asset or {}).get("status") or ""),
                **({"studio_asset_resolved_from": studio_from} if studio_from else {}),
            }
    return {
        "role": role,
        "entity_id": contract_asset_id,
        "library_asset_id": library_asset_id,
        "entity_name": display_name,
        "path": awaited_identity_path(inputs.awaited_asset_dir, category, contract_asset_id),
        "sha256": PENDING_SHA_SENTINEL,
        "qa_status": qa_status,
        "kind": kind,
        "qa_report": library_ref,
        "asset_origin": "EPISODE_NEW_ASSET",
        "binding_status": "PENDING_ASSET_LIBRARY_ARTIFACT",
        "asset_library_status": str((asset or {}).get("status") or "ABSENT_FROM_ASSET_LIBRARY"),
        "awaited": (
            f"stage 3(a) must produce {contract_asset_id} and register it in "
            f"{library_ref} with status LOCKED and qa.status PASS"
        ),
    }


def _topology_artifact(path: Any) -> bool:
    try:
        import scene_location_lock as _sll  # noqa: PLC0415
        return _sll.is_topology_diagram(str(path or ""))
    except Exception:  # noqa: BLE001
        return False


#: kinds of a scene binding that is a real picture of the room (ACTION_COVERAGE_V1 location lock)
ROOM_STILL_KIND = "SCENE_LOCATION_STILL"
ROOM_KEYFRAME_KIND = "SCENE_FIRST_KEYFRAME_AS_ROOM"


def made_with_room_binding(inputs: Any, shot_id: str, location_id: str) -> dict[str, Any] | None:
    """ROOM_STILL_KEPT_ON_REBUILD (ROAN order E01, device 0430, 2026-12-16): the room picture a keyframe on disk was
    made with, read from the episode's current manifest.  S5 rebuilds the manifest whenever Q1 is not all admitted yet
    (one rejected keyframe, a crashed review request); without this every other keyframe's prompt fell back to the
    topology wording, its bytes no longer matched the reviewed batch and no video could be submitted
    (MISSING_OR_STALE_ARTIFACT x21).  None when it was made without one, or that picture is gone or changed."""
    manifest = Path(getattr(inputs, "dir", ".")) / f"{getattr(inputs, 'episode', '')}_KEYFRAME_IMAGE_MANIFEST_V1.json"
    if not manifest.is_file():
        return None
    for task in (json.loads(manifest.read_text(encoding="utf-8")).get("tasks") or []):
        if str(task.get("shot_id") or "") != shot_id:
            continue
        for row in task.get("reference_bindings") or []:
            if (row.get("role") == "scene" and row.get("kind") in (ROOM_STILL_KIND, ROOM_KEYFRAME_KIND)
                    and str(row.get("entity_id") or "") == location_id and Path(str(row.get("path") or "")).is_file()
                    and sha256_file(Path(str(row["path"]))) == row.get("sha256")):
                return deepcopy(row)
    return None


def room_reference_binding(inputs: Any, shot: dict[str, Any], location_id: str) -> dict[str, Any] | None:
    """ACTION_COVERAGE_V1 location lock (owner 2026-12-09, Mac line L03 E02): a keyframe whose scene slot would be the
    top-down topology diagram (the series library row locked on it, or no plate at all) is drawn on a real picture of
    the room instead -- the series' people-free location still, else the scene's first generated keyframe -- so the
    keyframes of one scene stop inventing one room each (red-black club room, grey office, bar, EXIT room).

    Only for a shot whose own keyframe is not on disk yet: an existing keyframe keeps the binding (and the prompt
    bytes) it was made with.  None when there is no such picture (the caller keeps today's binding)."""
    try:
        shot_id = str(shot.get("shot_id") or "")
        keyframe_dir = Path(getattr(inputs, "dir", ".")) / "keyframes"
        if not shot_id:
            return None
        if any(keyframe_dir.glob(f"{shot_id}-keyframe-v*.png")):
            return made_with_room_binding(inputs, shot_id, location_id)
        import scene_location_lock as _sll  # noqa: PLC0415
        import scene_location_still as _sls  # noqa: PLC0415
        path: Path | None = _sls.registered_still(location_id, episode=inputs.episode, runtime_root=_np.RUNTIME_ROOT)
        kind, source_shot = ROOM_STILL_KIND, ""
        if path is None:
            scene_id = str(shot.get("scene_id") or "")
            for other in (getattr(inputs, "seedance", {}) or {}).get("shots") or []:
                sid = str(other.get("shot_id") or "")
                spec = other.get("prompt_spec") or {}
                if sid == shot_id or str(other.get("scene_id") or "") != scene_id or \
                        str((spec.get("space") or {}).get("location") or "") != location_id:
                    continue
                frame = _sll._latest_keyframe(keyframe_dir, sid)
                if frame is not None and not _sll.is_derived_tail(frame):
                    path, kind, source_shot = frame, ROOM_KEYFRAME_KIND, sid
                    break
        if path is None:
            return None
        return {
            "role": "scene", "entity_id": location_id, "library_asset_id": location_id, "entity_name": location_id,
            "path": str(path), "sha256": sha256_file(Path(path)), "qa_status": "PASS", "kind": kind,
            "view": "ROOM", "asset_origin": "EPISODE_NEW_ASSET", "binding_status": "BOUND_EXACT_SHA",
            **({"source_shot_id": source_shot} if source_shot else {}),
            **({"authority_token_sha256": room_still_token(location_id)} if kind == ROOM_STILL_KIND else {}),
            "transport_note": ("同一房间的实拍参考：只取墙面、家具、门窗与灯光；图中人物不定义任何人的脸，也不决定本帧站位。"
                               if kind == ROOM_KEYFRAME_KIND else "同一房间的无人空景：墙面、家具、门窗与灯光以此为准。"),
        }
    except Exception:  # noqa: BLE001 -- never blocks the manifest: today's binding stays
        return None


def room_still_pending(inputs: Any, shot: dict[str, Any]) -> bool:
    """LOCATION_STILL_FIRST (owner 2026-12-09): True when S5 makes this place's people-free still before the keyframe
    batch (nalu_pipeline.s5_location_stills_first sets NALU_LOCATION_STILL_FIRST=1) and this shot has no keyframe on
    disk yet (an existing keyframe keeps the binding and the prompt bytes it was made with)."""
    if os.environ.get("NALU_LOCATION_STILL_FIRST", "").strip() != "1":
        return False
    shot_id = str(shot.get("shot_id") or "")
    keyframe_dir = Path(getattr(inputs, "dir", ".")) / "keyframes"
    return bool(shot_id) and not any(keyframe_dir.glob(f"{shot_id}-keyframe-v*.png"))


def room_still_token(location_id: str) -> str:
    """The identity-token stand-in of a scene slot that is (or in the paid run will be) the people-free still: the
    prompt's IDENTITY-AUTHORITY token stays the same whether the unpaid run that prepares the reviewed prompt batch
    bound the topology plate (still not made yet) or the paid run binds the still (image_model_adapter)."""
    return "ROOM_STILL:" + str(location_id)


def mark_room_still_pending(inputs: Any, shot: dict[str, Any], row: dict[str, Any], location_id: str) -> dict[str, Any]:
    """LOCATION_STILL_FIRST: a topology scene slot whose people-free still S5 makes before this keyframe batch is
    worded (and tokened) as that room already, so the reviewed (unpaid) prompt bytes are the submitted (paid) ones."""
    if room_still_pending(inputs, shot):
        row["room_still_pending"] = True
        row["authority_token_sha256"] = room_still_token(location_id)
    return row


def scene_is_room_picture(bindings: list[dict[str, Any]]) -> bool:
    """The scene slot is (or, in this paid run, will be) a real picture of the room, not the topology diagram."""
    return any(row.get("role") == "scene" and (row.get("kind") in (ROOM_STILL_KIND, ROOM_KEYFRAME_KIND)
                                               or row.get("room_still_pending")) for row in bindings or [])


def scene_binding(inputs: Inputs, shot: dict[str, Any], subspace_row: dict[str, Any]) -> dict[str, Any]:
    """The single provider-facing scene reference.

    `submit_giggle_image_manifest.validate_task` requires exactly one binding
    with role scene/destination_scene.  When the stage-3(a) location plate for
    this shot's LOC id is registered and byte-verifiable it is used.  Until then
    the shot's own rendered subspace topology plate carries the role, exactly as
    the already-passing stage-3(a) location tasks do; the fallback is labelled so
    it can never be mistaken for a look reference.
    """
    location_id = str(((shot.get("prompt_spec") or {}).get("space") or {}).get("location") or "")
    bound = entity_binding(
        inputs, "scene", "scenes", location_id, location_id, "SCENE_ESTABLISHING_PLATE",
    )
    if bound["binding_status"] == "BOUND_EXACT_SHA" and not _topology_artifact(bound.get("path")):
        return bound
    room = room_reference_binding(inputs, shot, location_id)
    if room is not None:
        return room
    if bound["binding_status"] == "BOUND_EXACT_SHA":
        return mark_room_still_pending(inputs, shot, bound, location_id)
    row = deepcopy(subspace_row)
    mark_room_still_pending(inputs, shot, row, location_id)
    row.update({
        "role": "scene",
        "entity_id": location_id,
        "kind": "SHOT_SUBSPACE_LAYOUT_AS_SCENE_REFERENCE",
        "binding_status": "FALLBACK_LOCAL_TOPOLOGY_RENDER",
        "fallback_reason": "SCENE_PLATE_PENDING_STAGE_3A_ASSET_LIBRARY",
        "awaited": bound["awaited"],
        "awaited_path": bound["path"],
        "transport_note": (
            "俯视拓扑图承担唯一 scene 参考位，只提供空间布局与相对位置；"
            + (_render_style.look_text("TOPOLOGY_OUTPUT_ZH", getattr(inputs, "anime_look", None))
               if _render_style.is_anime(getattr(inputs, "render_style", None)) else
               "输出必须是实拍质感画面，不得画成地图、示意图、平面图或带任何标注线条。")
        ),
    })
    return row


def wardrobe_plate_excluded(spec: dict[str, Any], asset_id: str) -> bool:
    """Only explicitly reviewed conflicts may suppress an optional costume plate."""
    record = (spec.get("wardrobe_reference_exclusions") or {}).get(asset_id)
    if record is None:
        return False
    if not isinstance(record, dict) or not all(record.get(k) for k in ("reason", "evidence_ref")):
        raise ValueError(f"WARDROBE_EXCLUSION_EVIDENCE_REQUIRED:{asset_id}")
    if not (spec.get("wardrobe_state_overrides") or {}).get(asset_id):
        raise ValueError(f"WARDROBE_EXCLUSION_AUTHORED_STATE_REQUIRED:{asset_id}")
    return True


#: OTS_LISTENER_V1 (line owner 2026-11-23): a dialogue shot may show the non-speaking listener as an
#: over-the-shoulder foreground figure (back of the head and one shoulder, face never shown).
_OTS_VISIBILITY = re.compile(r"(?:^|_)(?:OTS|BACK_OF_(?:THE_)?HEAD)(?:_|$)"
                             r"|^BACK_AND_SHOULDERS?_ONLY$|^SHOULDERS?_AND_BACK_ONLY$")


def shot_ots_listener(spec: dict[str, Any], character_id: str) -> bool:
    """True when the shot's cast row declares this character as an over-the-shoulder / back-of-head figure."""
    for row in spec.get("cast") or []:
        if str(row.get("character_id") or "") == str(character_id):
            return bool(_OTS_VISIBILITY.search(str(row.get("face_visibility") or "").strip().upper()))
    return False


def shot_keeps_face_hidden(spec: dict[str, Any], character_id: str) -> bool:
    """True when the shot's cast row marks this character's face as not shown (NOT_MEASURABLE /
    FACE_OUT_OF_FRAME / an over-the-shoulder back-of-head figure)."""
    for row in spec.get("cast") or []:
        if str(row.get("character_id") or "") == str(character_id):
            value = str(row.get("face_visibility") or "").upper()
            return (value.endswith("NOT_MEASURABLE") or value.endswith("FACE_OUT_OF_FRAME")
                    or shot_ots_listener(spec, character_id))
    return False


#: face_visibility values that ask for a turned / hidden face on purpose (never told to turn to the camera)
_TURNED_FACE = re.compile(r"PROFILE|TWO_SHOT_LISTENER|BACK|OTS|OUT_OF_FRAME|NOT_MEASURABLE|HIDDEN|OFFSCREEN", re.I)


def readable_faces_line(spec: dict[str, Any], blocking: dict[str, Any]) -> str:
    """READABLE_FACES_V1 (焚骨宴 E09 S5, 2026-12-10): all four first keyframes failed Q1, three of them on
    IDENTITY_REFERENCE_COMPARISON_UNCERTAIN -- an entry state that turns the body (侧身让开、跪地朝左、伏地仰头、低头相向)
    came back as pure profiles / bowed heads the identity check cannot read, and the keyframe is also H3's identity
    anchor.  Every in-frame person whose face the shot does not hide on purpose keeps the face readable: frontal or
    three-quarter toward the camera, the body still doing what the entry state says."""
    names = []
    vis = {str(r.get("character_id") or ""): str(r.get("face_visibility") or "") for r in spec.get("cast") or []}
    for row in blocking.get("characters") or []:
        cid = str(row.get("character_id") or "")
        if not cid or shot_keeps_face_hidden(spec, cid) or _TURNED_FACE.search(vis.get(cid, "")):
            continue
        names.append(str(row.get("character") or cid))
    return readable_faces_text(names)


def readable_faces_text(names: list[str]) -> str:
    """The READABLE_FACES_V1 line for ``names`` ("" for none)."""
    if not names:
        return ""
    who = "、".join(names)
    return (f"脸：{who}的脸朝向镜头（正面或四分之三侧面），眉眼、鼻梁和下颌清楚可辨，不是纯侧脸、后脑或低头遮住的脸；"
            f"身体照入画状态侧转、跪或伏地，只是头和脸转向镜头（faces readable: frontal or three-quarter toward the "
            f"camera, never a pure profile or a bowed, hidden face; the body keeps its entry pose）。")


#: READABLE_FACE_PRECHECK_V1 (焚骨宴 E09 S5, 2026-12-11): free, deterministic text check of a keyframe request before
#: the paid image call.  Wording that turns an identity-locked person's face away (pure profile, back to camera, a
#: bowed hidden face) is rewritten into a readable three-quarter face (the READABLE_FACES_V1 framing); wording with no
#: safe rewrite is an advisory.  (pattern, replacement | None, reason).  Negated mentions (不是纯侧脸 / never a pure
#: profile) are the engine's own guard text and never match.
_FACE_HIDING = (
    (re.compile(r"纯侧脸|纯侧面|正侧面"), "四分之三侧脸", "PURE_PROFILE"),
    (re.compile(r"(?<!四分之三)(?<!两)侧脸(?![颊庞])"), "四分之三侧脸", "PROFILE"),
    (re.compile(r"背对镜头|背向镜头|背朝镜头"), "半侧身、脸四分之三转向镜头", "BACK_TO_CAMERA"),
    (re.compile(r"低头(?:看不见脸|看不清脸|遮住脸|不露脸)"), "微微低头、脸仍清楚可见", "BOWED_HIDDEN_FACE"),
    (re.compile(r"\bin (?:pure )?profile\b", re.I), "in three-quarter view toward the camera", "PURE_PROFILE"),
    (re.compile(r"\b(?:pure profile|profile only|profile view)\b", re.I), "three-quarter view toward the camera",
     "PURE_PROFILE"),
    (re.compile(r"\b(?:with (?:his|her|their) back to (?:the )?camera|back to (?:the )?camera)\b", re.I),
     "turned three-quarter toward the camera", "BACK_TO_CAMERA"),
    (re.compile(r"遮住(?:了)?(?:脸|面部)|遮脸|看不见脸|看不清脸|不露脸|剪影|背影|后脑|"
                r"\b(?:face hidden|hidden face|silhouette|from behind)\b", re.I), None, "FACE_HIDDEN"),
)
#: a body pose that turns the face away from a fixed camera (焚骨宴 E09: 侧身朝向对方 / 跪 / 伏 / 低头 came back as pure
#: profiles and bowed heads) -- not rewritten (the entry pose stays); the person gets the READABLE_FACES_V1 line when
#: the request has none for them
_FACE_AWAY_POSE = re.compile(r"侧身朝向|侧身对着|跪|伏在|伏地|趴|低着头|低头|垂首|俯身|\b(?:kneel\w*|prone|bow\w*)\b", re.I)
_NEGATION_BEFORE = re.compile(r"(?:不是|不要|不得|不能|不|没有|无|非|避免|禁止|never|not|no|nor|without)\s*\S{0,3}$",
                              re.I)
#: a negation earlier in the same comma-free span negates a list (「不是纯侧脸、后脑或低头遮住的脸」)
_NEGATION_SPAN = re.compile(r"不是|不要|不得|不能|不会|没有|并非|而非|避免|禁止|\b(?:never|not|without)\b", re.I)


def _negated(clause: str, at: int) -> bool:
    if _NEGATION_BEFORE.search(clause[max(0, at - 8):at]):
        return True
    span = re.split(r"[，,：:]", clause[:at])[-1]
    return bool(_NEGATION_SPAN.search(span))


def identity_critical_characters(spec: dict[str, Any], blocking: dict[str, Any],
                                 bindings: list[dict[str, Any]]) -> dict[str, str]:
    """character_id -> name of every person whose identity this keyframe locks: an identity plate is sent for them
    (role ``character`` binding -- the Q1 CHARACTER-IDENTITY-ADMISSION and H3's identity anchor) and the shot does
    not hide the face on purpose (NOT_MEASURABLE / OUT_OF_FRAME / OTS / a declared PROFILE or BACK view: the
    director's choice, never touched).  Same rule as :func:`readable_faces_line`.  Pure."""
    bound = {str(r.get("entity_id") or "") for r in bindings or [] if r.get("role") == "character"}
    vis = {str(r.get("character_id") or ""): str(r.get("face_visibility") or "") for r in spec.get("cast") or []}
    names = {str(r.get("character_id") or ""): str(r.get("character") or r.get("character_id") or "")
             for r in blocking.get("characters") or []}
    out = {}
    for cid in sorted(bound):
        if not cid or shot_keeps_face_hidden(spec, cid) or _TURNED_FACE.search(vis.get(cid, "")):
            continue
        out[cid] = names.get(cid) or cid
    return out


def readable_face_precheck(prompt: str, spec: dict[str, Any], blocking: dict[str, Any],
                           bindings: list[dict[str, Any]], task_key: str = "") -> tuple[str, list[dict[str, Any]]]:
    """READABLE_FACE_PRECHECK_V1: the keyframe request with face-hiding wording about an identity-critical person
    rewritten into a readable three-quarter face, plus one finding per hit ({character_id, reason, term, action
    REWRITTEN | ADVISORY, advisory}).  A hit belongs to the person named last before it in the same clause (else the
    first named after it); a clause about nobody, or about a person whose face the shot hides on purpose, is left
    alone.  Never a gate, never a model call.  Pure."""
    critical = identity_critical_characters(spec, blocking, bindings)
    if not critical or not prompt:
        return prompt, []
    every = {str(r.get("character_id") or ""): str(r.get("character") or "") for r in blocking.get("characters") or []}
    for row in bindings or []:
        if row.get("role") == "character" and row.get("entity_id"):
            every.setdefault(str(row["entity_id"]), str(row.get("entity_name") or ""))
    tokens = [(cid, tok) for cid, name in every.items() for tok in {cid, name} if tok]
    findings: list[dict[str, Any]] = []
    posed: dict[str, str] = {}
    out, pos = [], 0
    for m_clause in list(re.finditer(r"[^；;。\n]+", prompt)):
        start, end = m_clause.span()
        clause = prompt[start:end]
        out.append(prompt[pos:start])
        pos = end
        if clause.lstrip().startswith("脸："):     # READABLE_FACES_V1's own line
            out.append(clause)
            continue
        mentions = sorted((m.start(), cid) for cid, tok in tokens for m in re.finditer(re.escape(tok), clause))
        if not mentions:
            out.append(clause)
            continue
        edits: list[tuple[int, int, str]] = []
        for pattern, replacement, reason in _FACE_HIDING:
            for m in pattern.finditer(clause):
                if _negated(clause, m.start()):
                    continue
                if any(a < m.end() and m.start() < b for a, b, _ in edits):
                    continue
                before = [cid for at, cid in mentions if at < m.start()]
                owner = before[-1] if before else mentions[0][1]
                if owner not in critical:
                    continue
                action = "REWRITTEN" if replacement else "ADVISORY"
                findings.append({"character_id": owner, "character": critical[owner], "reason": reason,
                                 "term": m.group(0), "action": action,
                                 "advisory": f"READABLE_FACE_PRECHECK:{task_key}:{owner}:{reason}:{m.group(0)}"})
                if replacement:
                    edits.append((m.start(), m.end(), replacement))
                else:
                    edits.append((m.start(), m.end(), m.group(0)))
        for m in _FACE_AWAY_POSE.finditer(clause):
            if _negated(clause, m.start()):
                continue
            before = [cid for at, cid in mentions if at < m.start()]
            owner = before[-1] if before else mentions[0][1]
            if owner in critical and owner not in posed:
                posed[owner] = m.group(0)
        for a, b, text in sorted(edits, reverse=True):
            clause = clause[:a] + text + clause[b:]
        out.append(clause)
    out.append(prompt[pos:])
    result = "".join(out)
    covered = "".join(line for line in result.splitlines() if line.lstrip().startswith("脸："))
    uncovered = [cid for cid in critical if cid in posed and critical[cid] not in covered]
    if uncovered:
        result = result.rstrip("\n") + "\n" + readable_faces_text([critical[c] for c in uncovered]) + "\n"
        for cid in uncovered:
            findings.append({"character_id": cid, "character": critical[cid], "reason": "FACE_AWAY_POSE",
                             "term": posed[cid], "action": "READABLE_FACES_ADDED",
                             "advisory": f"READABLE_FACE_PRECHECK:{task_key}:{cid}:FACE_AWAY_POSE:{posed[cid]}"})
    return result, findings


def ots_listener_lines(spec: dict[str, Any]) -> list[str]:
    """One keyframe line per declared over-the-shoulder figure: present in frame, face never shown."""
    # DIRECTOR_TWO_SHOT_OTS_CLEANUP (US cartoon "Ransom of Red Chief" E01 2026-12-15, VU-009 35.8 s / VU-017 71.5 s,
    # keyframe "过肩前景：Bill Driscoll…" under a TWO decision: the same person twice in frame): a shot whose final
    # director framing is TWO shows both faces, so no over-the-shoulder line is emitted for it.
    grammar = (spec.get("director") or {}).get("shot_grammar") if isinstance(spec.get("director"), dict) else None
    if isinstance(grammar, dict) and str(grammar.get("framing") or "").strip().upper() == "TWO":
        return []
    lines = []
    for member in spec.get("cast") or []:
        cid = str(member.get("character_id") or "")
        if not cid or not shot_ots_listener(spec, cid):
            continue
        name = str(member.get("character") or cid)
        lines.append(f"过肩前景：{name}（{cid}）背对镜头位于前景画面边缘，只露出{name}的后脑与一侧肩膀，略虚焦；"
                     f"{name}不露脸、不说话（{name} is seen from behind in the "
                     f"foreground, over-the-shoulder: only the back of the head and one shoulder, slightly out of "
                     f"focus, at the frame edge; the face is never shown）。")
    return lines


def cast_face_binding(inputs: Inputs, asset_id: str, name: str) -> dict[str, Any]:
    """The face reference of a start frame: the headshot, or (CAST_FACE_AGREEMENT_V1) the bust / full-body plate when
    the headshot shows somebody else than the character's other pictures.  An episode that already has a keyframe
    manifest keeps the face its frames were planned with: its prompt batch was reviewed with those references."""
    row = entity_binding(inputs, "character", "characters", asset_id, name, "CHARACTER_IDENTITY_PLATE",
                         view=CHARACTER_FACE_VIEW)
    if row.get("binding_status") != "BOUND_EXACT_SHA" or row.get("view") != CHARACTER_FACE_VIEW:
        return row
    try:
        manifest = Path(getattr(inputs, "dir", ".")) / f"{getattr(inputs, 'episode', '')}_KEYFRAME_IMAGE_MANIFEST_V1.json"
        planned = [b for t in (json.loads(manifest.read_text(encoding="utf-8")).get("tasks") or [])
                   for b in t.get("reference_bindings") or []
                   if b.get("role") == "character" and b.get("entity_id") == asset_id] if manifest.is_file() else []
        if planned:
            if planned[0].get("face_agreement") and planned[0].get("view"):
                kept = entity_binding(inputs, "character", "characters", asset_id, name, "CHARACTER_IDENTITY_PLATE",
                                      view=str(planned[0]["view"]))
                return {**kept, "face_agreement": planned[0]["face_agreement"]}
            return row
        if _render_style.normalise(inputs.render_style) == _render_style.ANIME:
            return row
        from tools import cast_face_agreement as _cfa  # noqa: PLC0415
        asset = ((inputs.asset_library.get("assets") or {}).get("characters") or {}).get(row["library_asset_id"]) or {}
        choice = _cfa.agreeing_view(asset, inputs.engine_root,
                                    cache=Path(inputs.asset_library_path).parent / "cast_face_agreement.json")
        if choice:
            other = entity_binding(inputs, "character", "characters", asset_id, name, "CHARACTER_IDENTITY_PLATE",
                                   view=choice["view"])
            if other.get("binding_status") == "BOUND_EXACT_SHA":
                return {**other, "face_agreement": choice}
    except Exception:  # noqa: BLE001 - the headshot as before
        pass
    return row


def build_bindings(inputs: Inputs, shot_id: str, gate_ref: str) -> tuple[list[dict[str, Any]], list[str], list[str]]:
    shot = inputs.shots[shot_id]
    sp_task = inputs.subspace_tasks[shot_id]
    space_rows = map_bindings(inputs, shot_id, sp_task, gate_ref)
    scene_row = scene_binding(inputs, shot, space_rows[2])

    blocking = sp_task.get("blocking") or {}
    character_ids: list[str] = []
    prop_ids: list[str] = []
    face_rows: list[dict[str, Any]] = []
    wardrobe_rows: list[dict[str, Any]] = []
    prop_rows: list[dict[str, Any]] = []
    for entry in blocking.get("characters") or []:
        asset_id = str(entry.get("character_id") or "")
        if not asset_id or asset_id in character_ids:
            continue
        character_ids.append(asset_id)
        name = str(entry.get("character") or asset_id)
        # Roger 2026-09-18 ②: the front neutral headshot is the face reference and leads the
        # sequence; the full-body plate is demoted to a wardrobe reference.
        # K075 (nalu E14 巡山者乙): a person this shot keeps faceless (back, hands, feet) gets no face
        # plate -- a headshot tells the image model to show that face.  The wardrobe plate stays.
        if not shot_keeps_face_hidden(shot.get("prompt_spec") or {}, asset_id):
            face_rows.append(cast_face_binding(inputs, asset_id, name))
        if not wardrobe_plate_excluded(shot.get("prompt_spec") or {}, asset_id):
            wardrobe_rows.append(entity_binding(inputs, "character_wardrobe", "characters", asset_id, name,
                                                "CHARACTER_WARDROBE_PLATE", view=CHARACTER_WARDROBE_VIEW))
    for entry in blocking.get("props") or []:
        asset_id = str(entry.get("prop_id") or "")
        if not asset_id or asset_id in prop_ids:
            continue
        prop_ids.append(asset_id)
        prop_rows.append(entity_binding(
            inputs, "prop", "props", asset_id,
            str(entry.get("prop") or asset_id), "PROP_IDENTITY_PLATE",
        ))
    optional_background_ids: set[str] = set()
    prompt_cast = ((shot.get("prompt_spec") or {}).get("cast") or [])
    for cast_row in prompt_cast:
        if str(cast_row.get("screen_slot") or "").startswith("BACKGROUND_"):
            optional_background_ids.add(str(cast_row.get("character_id") or ""))
    # K059 wardrobe drop is a declared-work decision, not an episode rule.  The work id comes
    # from the asset library this batch binds against; the substitute evidence is the authored
    # 服装锁 text that build_prompt will print for every character in this shot.
    work_id = str(inputs.asset_library.get("project_id") or "").strip()
    wardrobe_decision = wardrobe_reference_decision(work_id, episode=inputs.episode)
    wardrobe_text_present = bool(character_ids) and all(
        bool(inputs.wardrobe_by_character.get(asset_id)) for asset_id in character_ids
    )
    rows, dropped = cap_non_character_bindings(
        space_rows + face_rows + [scene_row] + wardrobe_rows + prop_rows,
        optional_character_ids=optional_background_ids,
        wardrobe_decision=wardrobe_decision,
        wardrobe_text_present=wardrobe_text_present,
        episode=inputs.episode,
    )
    policy_report = getattr(inputs, "wardrobe_policy_report", None)
    if policy_report is None:
        policy_report = {"work_id": work_id or None, "decision": wardrobe_decision, "shots": {}}
        setattr(inputs, "wardrobe_policy_report", policy_report)
    policy_report["shots"][shot_id] = {
        "wardrobe_text_present": wardrobe_text_present,
        "wardrobe_rows_authored": len(wardrobe_rows),
        "wardrobe_rows_kept": sum(1 for r in rows if str(r["role"]) == "character_wardrobe"),
    }
    if dropped:
        report = getattr(inputs, "reference_cap_report", None)
        if report is None:
            report = {}
            setattr(inputs, "reference_cap_report", report)
        report[shot_id] = [{"role": r["role"], "entity_id": r.get("entity_id"), "reason": r["dropped_reason"]} for r in dropped]

    order = [BINDING_ROLE_ORDER.index(str(row["role"])) for row in rows]
    if order != sorted(order):
        raise ValueError(f"{shot_id}: reference binding order violates episode->place->subspace->character->scene->character_wardrobe->prop")
    return rows, character_ids, prop_ids


# --------------------------------------------------------------------------- #
# prompt
# --------------------------------------------------------------------------- #

def keyframe_framing_rule(inputs: "Inputs", shot: dict[str, Any], spec: dict[str, Any]) -> dict[str, Any] | None:
    """CAMERA_GRAMMAR_V1 scale-aware fixed-element rule for this shot's keyframe; None when unstamped."""
    try:
        from tools import camera_grammar_policy as _cgp
    except ImportError:  # pragma: no cover - tools/ on sys.path instead
        import camera_grammar_policy as _cgp
    if not _cgp.active(inputs.contract, episode=inputs.episode):
        return None
    # a frame with nobody in it (POV insert of an object) frames the object, never "head and shoulders"
    people = _cgp.framed_people(spec.get("cast"))
    return _cgp.shot_fixed_element_rule(shot, spec, people)


def frame_edge_line(framing_rule: dict[str, Any] | None, people_count: int) -> str:
    """FRAME_EDGE_V1: the last word of the prompt on where the frame ends and how several people stand in it."""
    edge = (framing_rule or {}).get("frame_edge_zh")
    if not edge:
        return ""
    line = (f"{edge}，把人裁断；脚、鞋和地板都在画面外，不画（上文写到的鞋和地面只是为了不变样）。"
            "不为了交代房间把镜头拉远；背景只露出人身后的一角。")
    if people_count > 1:
        line += ("几个人离镜头有远有近，前后错开、可以互相遮住一点，各有各的重心和手上的事；不等距站成一排。"
                 "左右位置照上文。（Staggered in depth and overlapping, never a row of evenly spaced standing figures; "
                 "no feet, no shoes, no floor in the picture.）")
    return line


def fixed_elements_prompt_line(framing_rule: dict[str, Any] | None, fixed_ids: str) -> str:
    """The keyframe prompt's fixed-element line; ``framing_rule`` None (unstamped) = the legacy wording."""
    if framing_rule and framing_rule["mode"] == "NONE_REQUIRED":
        who = "人物" if framing_rule.get("people", True) else "物件"
        return (f"背景固定元素（{framing_rule['scale']} 近景：不要求出现；{who}占满画面，最多一两件在{who}身后"
                f"局部、虚化露出，露出的仍与拓扑图相对位置一致）：{fixed_ids}")
    if framing_rule and framing_rule["mode"] == "AT_MOST_TWO":
        return (f"可见固定元素（MEDIUM 中景：最多出现其中 {framing_rule['max_required']} 件，"
                f"其余不入画；出现的与拓扑图相对位置一致）：{fixed_ids}")
    if framing_rule and framing_rule["mode"] == "AS_FRAMED":
        return f"可见固定元素（只画落在取景范围里的，范围外的不入画；出现的与拓扑图相对位置一致）：{fixed_ids}"
    return f"可见固定元素（必须全部出现且相对位置与拓扑图一致）：{fixed_ids}"


def room_furniture_line(spec: dict[str, Any], bindings: list[dict[str, Any]]) -> str:
    """ROOM_FURNITURE_IN_WORDS_V1 (ROAN "Everyday finds" E02, 2026-12-16): the prompt named the furniture by map ids only
    (FIXED-BIRCH-KITCHEN-1), so the long table came back round in one frame and as a second table where the counter
    should be.  The place's own description, '' when there is none or no picture of the room is sent."""
    words = " ".join(str((spec.get("space") or {}).get("location_name") or "").split())
    if not words or not any(str(b.get("role")) == "scene" for b in _pre.transmitted_bindings(bindings)):
        return ""
    return ("这个地点的固定陈设（露出哪一件，就是场景参考图里的那一件：形状、大小、颜色、位置都照它；"
            f"不换样子，也不另添一张同类的）：{words}")


def keyframe_eyeline(framing_rule: dict[str, Any] | None, role: dict[str, Any], spec: dict[str, Any],
                     visible_ids: list[str], contract: dict[str, Any], aspect: str = "9:16") -> str:
    """CAMERA_GRAMMAR_V1 speaking shot (line owner 2026-10-26, lab Holmes E05): the same off-lens eyeline as the H3
    prompt (camera_grammar_policy.speaker_gaze_side), so the start image already looks toward the listener's side
    and not into the lens.  "" when unstamped, silent, or the speaker is not in frame."""
    try:
        from tools import camera_grammar_policy as _cgp
    except ImportError:  # pragma: no cover - tools/ on sys.path instead
        import camera_grammar_policy as _cgp
    speaker_id = str(role.get("dialogue_speaker_id") or "").strip()
    if framing_rule is None or not str(spec.get("dialogue") or "").strip() or speaker_id not in visible_ids:
        return ""
    listener_id = str(role.get("dialogue_listener_id") or "").strip()
    names = {str(r.get("character_id") or r.get("entity_id") or ""): str(r.get("canonical_name") or "")
             for r in contract.get("character_entities") or [] if isinstance(r, dict)}
    side = _cgp.speaker_gaze_side(speaker_id, listener_id, declared=_cgp.declared_listener_side(role, spec)
                                  or _take.listener_side(spec, speaker_id, listener_id), cast_ids=visible_ids)
    speaker = str(role.get("dialogue_speaker") or names.get(speaker_id) or speaker_id)
    listener = str(role.get("dialogue_listener") or names.get(listener_id) or "") if listener_id else ""
    listener_in_frame = bool(listener_id and listener_id in visible_ids)
    line = _cgp.keyframe_eyeline_line(speaker, side["side"], listener, listener_in_frame=listener_in_frame)
    if aspect == "16:9" and listener_in_frame:
        # LANDSCAPE_16x9_CRAFT_V1 §2: the two people hold the sides of the wide frame on one axis
        line += _cgp.keyframe_landscape_position_line(speaker, side["side"], listener)
    return line


def keyframe_sides(spec: dict[str, Any], visible_ids: list[str], contract: dict[str, Any]) -> str:
    """STEADY_TAKE_V1: who is on which side of this frame, when the writer said so (every start frame of the scene says
    the same; Everyday finds E02 swapped brother and sister at three clip starts)."""
    names = {str(r.get("character_id") or r.get("entity_id") or ""): str(r.get("canonical_name") or "")
             for r in contract.get("character_entities") or [] if isinstance(r, dict)}
    return _take.keyframe_line(spec, visible_ids, names)


def describe_blocking(rows: list[dict[str, Any]], id_field: str, name_field: str) -> str:
    parts = [
        f"{row.get(name_field) or row.get(id_field)}（{row.get(id_field)}）位于 {row.get('zone_id')}"
        f" 坐标 {row.get('position')} 朝向 {row.get('facing')}"
        for row in rows or []
    ]
    return "；".join(parts) if parts else "无"


#: Built-interior clauses that must not reach a shot whose location declares no buildings.
_EXTERIOR_DROP = ("木构穿斗/抬梁屋架、瓦顶或压雪茅顶带出檐、直棂格窗、夯土院墙与木板门；", "屋内以铜盆太阳石为唯一光源，肤色暖；",
                  "屋内铜盆太阳石为唯一光源；", "院中石盆光与雪面反光；")


def _is_exterior(inputs: "Inputs", shot: dict[str, Any]) -> bool:
    """True when the shot's scene declares an outdoor location (…-EXT).

    Read from the contract's own scene_states by the shot's scene_id.  Deliberately
    NOT stored on the shot's scene_state dict: adding a field there changes every
    compiled prompt in the episode and makes a one-scene fix churn the whole batch.
    A scene with no declared location keeps the old unscoped behaviour.
    """
    scene_id = str(shot.get("scene_id") or "")
    for row in inputs.contract.get("scene_states") or []:
        if str(row.get("scene_id") or "") == scene_id:
            return str(row.get("location_id") or "").strip().upper().endswith("-EXT")
    return False


def _exterior_design(text: str) -> str:
    for clause in _EXTERIOR_DROP:
        text = text.replace(clause, "")
    return text.strip("；") or "山林外景：落叶松、云杉、白桦与积雪，无任何人造物"


def _exterior_lighting(text: str) -> str:
    for clause in _EXTERIOR_DROP:
        text = text.replace(clause, "")
    return text.strip("；")


from tools import visual_culture_contract as _vcc  # noqa: E402
from tools import location_kind as _location_kind  # noqa: E402  OPEN_LOCATION_WORDING_V1
from tools import wardrobe_text as _wardrobe_text  # noqa: E402  OPTIONAL_GARMENT_RESOLVED_V1 / WARDROBE_NOT_LEDGER_PROP_V1

#: WARDROBE_NOT_LEDGER_PROP_V1: a ledger place on the body ("<name>.脸"): a prop worn there stays part of the look
_WORN_PLACE_ZH = re.compile(r"\.(?:脸|面|脸上|头|头上|发|发间|颈|脖子|腰|腰间|背|背上|身上)$")


def costume_prop_names_zh(spec: dict[str, Any]) -> list[str]:
    """WARDROBE_NOT_LEDGER_PROP_V1 (El hombre de España E01 ~60-66 s, two pens at once): the zh names of the shot's
    ledger props, which the 服装锁 must not restate (the ledger states where each one is) -- a prop worn on the body
    (a mask on the face) excepted."""
    spec = spec if isinstance(spec, dict) else {}
    cont = spec.get("continuity") if isinstance(spec.get("continuity"), dict) else {}
    start = ((cont.get("state") or {}).get("start") or {}) if isinstance(cont.get("state"), dict) else {}
    worn = {str(pid) for pid, st in ((start.get("props") or {}) if isinstance(start.get("props"), dict) else {}).items()
            if _WORN_PLACE_ZH.search(str((st or {}).get("place") or ""))}
    names: list[str] = []
    for row in (spec.get("props") or []) + (cont.get("props") or []) + (cont.get("held") or []):
        if not isinstance(row, dict) or str(row.get("prop_id") or "") in worn:
            continue
        if _WORN_PLACE_ZH.search(str(row.get("place") or "")):
            continue
        for key in ("prop", "name", "aliases"):
            values = row.get(key) if isinstance(row.get(key), list) else [row.get(key)]
            for value in values:
                text = str(value or "").strip()
                if text and text not in names:
                    names.append(text)
    return names


#: ONE_BODY_PER_SHOT_V1: no twin of anyone; props, garments and injuries set up earlier in the scene persist
ONE_BODY_ZH = "；无分身；本场先前已出现的道具、服饰与伤势仍在原处、不复原"


#: era locks the East-Asian period ban (禁欧洲、板甲、黑金) never applies to
_NO_PERIOD_BAN_ERAS = {"AUTHORED_WORLD", *_vcc.CONTEMPORARY_ERA_LOCKS}  # ERA_SCOPED_PERIOD_LOCK_V1: one shared set


def _place_texts(spec: dict[str, Any] | None) -> list[str]:
    spec = spec if isinstance(spec, dict) else {}
    space = spec.get("space") if isinstance(spec.get("space"), dict) else {}
    out = [str(space.get(k) or "") for k in ("location_en", "subspace_en")]
    cont = spec.get("continuity") if isinstance(spec.get("continuity"), dict) else {}
    for row in list((cont.get("people") or {}).values()) + list(spec.get("cast") or []):
        if isinstance(row, dict) and row.get("where_en"):
            out.append(str(row["where_en"]))
    return [t for t in out if t]


def open_place(spec: dict[str, Any] | None, contract: dict[str, Any] | None = None, shot_id: str = "") -> bool:
    """OPEN_LOCATION_WORDING_V1 (tools/location_kind.py): the shot's English location / people's places name an open
    place.  The builder's shots come from the editorial manifest, whose space carries only the location ids (El hombre
    de España E01 S5, 2026-12-15), so the same shot of the generation contract is read too."""
    texts = _place_texts(spec)
    if contract and shot_id:
        row = next((r for r in contract.get("shots") or [] if isinstance(r, dict)
                    and str(r.get("shot_id") or "") == str(shot_id)), None)
        if row:
            texts += _place_texts(row.get("prompt_spec"))
    return _location_kind.open_location_text(" ".join(texts))


def visual_culture_block(contract: dict[str, Any], *, exterior: bool = False, shot_scale: Any = None,
                         people: bool = True, aspect: str = "9:16") -> str:
    """World/美术/色彩/光线/质感 for one shot.

    ``exterior`` scopes the two lines that describe built interiors: on a forest,
    mountain or snowfield shot the 美术 and 光线 lines used to carry 木构屋架、瓦顶、
    夯土院墙 and 屋内铜盆光 verbatim, and the image model drew a hut in a place the
    space map declares has no buildings at all (E14 S11-03, twice).  Only the
    built-interior clauses are dropped; the world, palette and texture stay.

    ``shot_scale`` (line owner 2026-11-25, "AI face"): a live-action shot also gets the positive skin description,
    full pore / lip-line detail at MEDIUM_CLOSE_UP and closer, overall tone only at wider scales, none when
    ``people`` is False (an empty plate or a prop insert); quality-booster words ("8K", "电影质感" ...) in the
    authored texture line are dropped.
    """
    palette = contract.get("palette_system") or {}
    return "\n".join([
        f"【视觉文化档案】{contract.get('profile_id')}",
        f"世界：{contract.get('story_world')}",
        f"美术：{_exterior_design(str(contract.get('production_design') or '')) if exterior else contract.get('production_design')}",
        f"色彩：底色{palette.get('base')}；点色{palette.get('accent')}；肤色{_render_style.anime_skin_text(palette.get('skin')) if _render_style.is_anime(contract) else palette.get('skin')}",
        f"光线：{_exterior_lighting(str(contract.get('lighting_language') or '')) if exterior else contract.get('lighting_language')}",
        f"质感：{_vcc.image_texture(contract) if _render_style.is_anime(contract) else _render_style.strip_quality_boosters(contract.get('image_texture'))}",
        _render_style.aspect_frame_zh(aspect) + "画面内不得出现任何文字、字幕、水印、logo。"
        # the period ban belongs to the East-Asian period lock; an AUTHORED_WORLD contract (Victorian London,
        # sci-fi, modern) must not be told 禁欧洲 (holmes lab E01 2026-10-23)
        # ... nor a contemporary one (El hombre de España E01 2026-12-15: modern Barcelona, era_lock CONTEMPORARY)
        + ("" if str(contract.get("era_lock") or "").upper() in _NO_PERIOD_BAN_ERAS
           or _vcc.is_contemporary_era(contract) else "禁欧洲、板甲、黑金。")
        # SD-TEST-1 (ROAN 2026-12-03): plain props -- no writing / brand marks on props and costumes (ROAN jobs)
        + _plain_props.keyframe_zh(_np.RUNTIME_ROOT),
        # live-action skin finish (line owner 2026-11-24, KO E01 oily face); anime keeps its own texture line
        *([] if _render_style.is_anime(contract) else [_render_style.LIVE_SKIN_FINISH_ZH]),
        *([_render_style.live_skin_positive(shot_scale, "zh")] if people and not _render_style.is_anime(contract)
          else []),
    ])


#: CONTINUITY_V1 action-match heads: the entry IS a moment inside an ongoing action (continuity_plan)
IN_PROGRESS_ENTRY_HEADS = ("动作进行中：", "承上一拍动作：", "动作进行中:", "承上一拍动作:")


def entry_is_in_progress(entry_state: str) -> bool:
    return str(entry_state or "").strip().startswith(IN_PROGRESS_ENTRY_HEADS)


#: AIRBORNE_GROUNDING_V1 (Mac line L01 E01 S04-01 / S05-01, 2026-12-08): people flying across the purple sky got the
#: hard constraint "人物脚底落地" -- two opposite physical requirements on one first frame
AIRBORNE = re.compile(r"飞行|飞在|飞过|掠过[^，。；]{0,6}(?:天|空)|御剑|御空|凌空|腾空|悬空|半空|空中|浮在|跃起|跃在|坠落|"
                      r"\b(?:fly|flies|flying|airborne|mid-air|midair|hover(?:s|ing)?|levitat\w*)\b", re.I)


def airborne_text(shot: dict, spec: dict, entry_state: str) -> str:
    """The text that says where the people are at the first frame: the entry state and every person's where."""
    people = ((spec.get("continuity") or {}).get("people") or {}) if isinstance(spec, dict) else {}
    wheres = " ".join(str((row or {}).get("where") or "") + " " + str((row or {}).get("where_en") or "")
                      for row in people.values() if isinstance(row, dict))
    return " ".join([str(entry_state or ""), wheres])


def grounding_line(line: str, text: str) -> str:
    """The realism line, with "feet on the ground" replaced for a frame whose people fly / hang in the air."""
    if not AIRBORNE.search(str(text or "")):
        return line
    return line.replace("人物脚底落地", "飞行或悬空的人物身体离地、姿态符合飞行方向（不画脚下地面接触）")


def hard_no_completion_line(entry_state: str) -> str:
    """The still's no-later-state constraint, consistent with the bound entry (焚骨宴 E01 S5, 2026-12-04).

    An action-match entry (「动作进行中：绣鞋已经在春杏后腰上碾着」) is itself a mid-action moment; the old
    fixed sentence also forbade 「动作进行中的瞬间」 and so contradicted the entry it had just bound.
    """
    if entry_is_in_progress(entry_state):
        return ("只画 entry_state 所写的这一个动作进行中的瞬间，动作停在这一刻；"
                "不得画出本镜动作的结果态，也不得画出任何在 entry_state 之后才成立的状态。")
    return "不得画出本镜动作的结果态、动作进行中的瞬间，或任何在 entry_state 之后才成立的状态。"


def has_forbidden_word(text: str) -> str | None:
    for word in FORBIDDEN_EXTEND_WORDS:
        if word in text:
            return word
    return None


#: compiler heads a state sentence may carry before its owner's name
_STATE_HEAD = re.compile(r"^(?:收在动作中|动作进行中|承上一拍动作|承上一拍|开场)[：:]")
#: a visible, non-acting participant whose authored state belonged to someone else
WRONG_OWNER_STANDBY = "保持已声明站位与出入画状态，闭口，不执行主动作，不接管其他实体动作"
WRONG_OWNER_SPEAKER_STANDBY = "保持已声明站位与出入画状态，不执行主动作，不接管其他实体动作"


def _name_labels(entity_names: dict[str, str]) -> list[tuple[str, str]]:
    return sorted(((str(n), str(e)) for e, n in entity_names.items() if str(n or "").strip()),
                  key=lambda x: -len(x[0]))


def state_lead_entity(text: str, entity_names: dict[str, str]) -> str:
    """The entity a state sentence opens with (after a compiler head such as 「收在动作中：」), else ""."""
    body = _STATE_HEAD.sub("", str(text or "").strip())
    for label, entity_id in _name_labels(entity_names):
        if body.startswith(label):
            return entity_id
    return ""


def collapse_doubled_name(text: str, entity_names: dict[str, str]) -> str:
    """「阿拾阿拾背对着门」 -> 「阿拾背对着门」 (a name prefixed onto text that already opened with it)."""
    text = str(text or "")
    head = _STATE_HEAD.match(text)
    prefix, body = (head.group(0), text[head.end():]) if head else ("", text)
    for label, _ in _name_labels(entity_names):
        while body.startswith(label + label):
            body = body[len(label):]
    return prefix + body


#: CREATURE_ACTOR_VISIBLE: the state of a non-character actor whose shot opens on another entity's carried move
CREATURE_ACTOR_STANDBY = "在画内，处于本镜动作的起势（按下方动作姿态画），不重复上一拍别人的动作"


def wrong_owner_replacement(role: dict[str, Any], entity_id: str, entry_state: str, visible: set[str]) -> str:
    if entity_id not in visible:
        return ""
    if entity_id == str(role.get("primary_actor_id") or role.get("primary_actor_entity_id") or ""):
        return entry_state
    if entity_id == str(role.get("dialogue_speaker_id") or ""):
        return WRONG_OWNER_SPEAKER_STANDBY
    return WRONG_OWNER_STANDBY


def keyframe_entity_names(spec: dict[str, Any], blocking: dict[str, Any] | None = None) -> dict[str, str]:
    """Character id -> display name for the role ownership check (shot cast, blocking rows, role names)."""
    names: dict[str, str] = {}
    for row in [*(spec.get("cast") or []), *((blocking or {}).get("characters") or [])]:
        if isinstance(row, dict) and row.get("character_id") and (row.get("character") or row.get("name")):
            names.setdefault(str(row["character_id"]), str(row.get("character") or row.get("name")))
    role = spec.get("role_semantic_disambiguation") or {}
    for id_key, name_key in (("primary_actor_id", "primary_actor"), ("dialogue_speaker_id", "dialogue_speaker"),
                             ("dialogue_listener_id", "dialogue_listener"), ("action_patient_id", "action_patient")):
        if role.get(id_key) and role.get(name_key):
            names.setdefault(str(role[id_key]), str(role[name_key]))
    return names


def pov_insert_role(role: dict[str, Any], key_moment: Any, visible_contract_ids: list[str],
                    props: list[Any] | None = None, entity_names: dict[str, str] | None = None) -> dict[str, Any]:
    """A point-of-view insert frames what the seer sees, never the seer.  A contract compiled before the compiler
    knew this names the seer as the insert's actor while only the seen hand's owner (or nobody) is visible
    (焚骨宴 E05 S03-13 2026-12-06: 阿拾 sees 侯爷's fingertips on the token -> ENTRY_STATE_BINDS_TO_ABSENT_ACTOR).
    Rebind the actor to the visible character, else to the shown prop; the seer is never pulled into frame."""
    key = key_moment if isinstance(key_moment, dict) else {}
    seer = str(key.get("seer") or "").strip()
    actor_id = str((role or {}).get("primary_actor_id") or "").strip()
    kind = str((role or {}).get("primary_actor_kind") or "CHARACTER").upper()
    visible = [str(x) for x in visible_contract_ids if str(x)]
    if key.get("role") != "POV_INSERT" or not seer or actor_id != seer or kind != "CHARACTER" or seer in visible:
        return role
    role = deepcopy(role)
    role["pov_actor_rebound_from_seer"] = seer
    if visible:
        role["primary_actor_id"] = visible[0]
        role["primary_actor"] = (entity_names or {}).get(visible[0]) or visible[0]
        return role
    prop = next((p for p in props or [] if isinstance(p, dict) and (p.get("prop_id") or p.get("entity_id"))), {})
    pid = str(prop.get("prop_id") or prop.get("entity_id") or "")
    role.update({"primary_actor_id": "", "primary_actor_kind": "PROP" if pid else "ENVIRONMENT",
                 "primary_actor": str(prop.get("prop") or pid) if pid else "环境本身（无人物空镜）"})
    if pid:
        role["primary_actor_entity_id"] = pid
    return role


def normalize_keyframe_role_semantics(
    role_value: dict[str, Any], *, shot_id: str, entry_state: str,
    visible_contract_ids: list[str], completion_state: str = "",
    primary_action: str = "",
    entity_names: dict[str, str] | None = None,
) -> dict[str, Any]:
    """Normalize an authored role graph for an entry-frame image task.

    The v4 adapter may legitimately name an off-screen dialogue listener without
    adding that listener to the visible cast.  The role gate nevertheless
    requires every authored participant to have matching state/presence keys.
    Add only participants already named by the contract; never infer a role or
    promote an off-screen participant into the provider-visible cast.
    """
    role = deepcopy(role_value or {})
    if not role:
        return role
    role.setdefault("schema", "qingshan.role_semantic_disambiguation.v1")
    role.setdefault("status", "PASS")
    role.setdefault("shot_id", shot_id)
    role.setdefault("forbidden_role_swaps", True)
    if role.get("dialogue_speaker") and not role.get("dialogue_listener"):
        role.setdefault("dialogue_mode", "SELF_DIRECTED_SPEECH")

    states = dict(role.get("entity_states") or {})
    presence = dict(role.get("entity_presence") or {})
    visible = set(map(str, visible_contract_ids))
    # A carded creature (PROP-… id) the contract itself marks VISIBLE_AND_IDENTITY_LOCKED is on screen in
    # this frame: without this it was labelled 「本首帧不入画」 while the entry sentence described it
    # (nalu E13 S03-01 leopard / S05-01 snow ape).  Only an explicit contract mark counts, so contracts
    # that never set presence for a non-character keep their prompt bytes.
    visible |= {str(k) for k, v in presence.items()
                if str(k).startswith("PROP-") and str(v) == "VISIBLE_AND_IDENTITY_LOCKED"}
    # The renderer prints the entry_state sentence verbatim and then binds the people
    # on screen to it under one hard lock.  When the contract declares a character as
    # this shot's actor but leaves them out of the visible cast, the code further down
    # silently labels that actor ABSENT_REFERENCE_ONLY / "本首帧不入画" while the
    # sentence still describes them acting: the prompt then carries both "冯易安转过身
    # 朝向门口" and "画面内无人物；空镜", and the provider picks one.  nalu E11 S03-01
    # (2026-10-07) was paid for and came back as the shot's completion state — an empty
    # doorway.  Refuse it here instead of letting the model resolve the contradiction.
    actor_kind = str(role.get("primary_actor_kind") or "CHARACTER").upper()
    actor_id = str(role.get("primary_actor_id") or "").strip()
    # CREATURE_ACTOR_VISIBLE (Mac line L01 E02 S01-08, 2026-12-09): the gate monster is the shot's actor
    # (CREATURE_ROLE_V1: primary_actor_kind PROP, primary_actor_entity_id = its card id) but the compiler marks
    # presence for people only, so the keyframe locked it 「本首帧不入画」 while the action-kind line asked for "the
    # beast's whole body coiled".  A non-character actor the contract does not mark absent is in the frame.
    actor_entity = str(role.get("primary_actor_entity_id") or "").strip()
    if actor_entity.startswith("PROP-") and actor_kind in {"PROP", "CREATURE", "ANIMAL"} and \
            str(presence.get(actor_entity) or "VISIBLE_AND_IDENTITY_LOCKED") == "VISIBLE_AND_IDENTITY_LOCKED":
        visible.add(actor_entity)
        presence[actor_entity] = "VISIBLE_AND_IDENTITY_LOCKED"
    if entry_state and actor_kind == "CHARACTER" and actor_id and actor_id not in visible:
        raise ValueError(f"{shot_id}: ENTRY_STATE_BINDS_TO_ABSENT_ACTOR:{actor_id}")
    participant_keys = []
    for id_key, name_key in (
        ("primary_actor_id", "primary_actor"),
        ("dialogue_speaker_id", "dialogue_speaker"),
        ("dialogue_listener_id", "dialogue_listener"),
        ("action_patient_id", "action_patient"),
    ):
        # a non-character actor/patient (creature card) has an empty *_id and its id in *_entity_id; falling
        # back to the display name added a second, name-keyed ABSENT entry for the same visible creature
        entity_key = id_key.replace("_id", "_entity_id")
        value = str(role.get(id_key) or role.get(entity_key) or role.get(name_key) or "").strip()
        if value:
            participant_keys.append(value)
    body_part_owner = str(role.get("body_part_owner") or "").strip()
    if body_part_owner:
        participant_keys.append(body_part_owner)

    # Older v4 adapters called the authored entry-state mapping
    # ``entity_states``.  Accept that canonical field as a compatibility
    # source, while preferring the explicit v1 ``entity_entry_states`` field.
    # This preserves authored states and never derives a pose from completion
    # text or silently invents one for a visible participant.
    entry_states = (role.get("entity_entry_states")
                    or role.get("entity_states")
                    or {})
    if not isinstance(entry_states, dict):
        raise ValueError(f"{shot_id}: ENTITY_ENTRY_STATES_MUST_BE_MAPPING")
    participants = list(dict.fromkeys([*states, *presence, *participant_keys, *visible_contract_ids]))
    # A video trajectory is not a still-image entry pose. Never copy a shared
    # sentence to several people, or silently select an end-state from it.
    states = {}
    for entity_id in participants:
        presence.setdefault(
            entity_id,
            "VISIBLE_AND_IDENTITY_LOCKED" if entity_id in visible else "ABSENT_REFERENCE_ONLY",
        )
        explicit = str(entry_states.get(entity_id) or "").strip()
        # Some older adapters populated ``entity_states`` from the shot's
        # completion text.  That value is invalid for a still entry frame;
        # repair the compatibility representation from the authored entry
        # state instead of leaking the result state into the prompt.
        # The screenplay compiler can also derive the subject's state from the
        # full action line, so it equals (or quotes) ``primary_action`` -- the
        # entry-only gate then rejects the required role block (0899 E22 S5
        # PRIMARY_ACTION_LEAK).  Repair that the same way.
        if explicit and (
            (completion_state and explicit == completion_state)
            or (primary_action and primary_action in explicit)
        ):
            # the shot's entry_state belongs to its primary actor; a listener / bystander whose seeded state was the
            # completion (a 听= reaction) gets the standby pose, never the actor's entry -- Mac line L01 E02 S01-15
            # bound 「承上一拍动作：魔物前腿已经跪进裂开的地面…」 to the listener 君离尘
            leak_actor = str(role.get("primary_actor_id") or role.get("primary_actor_entity_id") or "")
            explicit = (wrong_owner_replacement(role, entity_id, entry_state, visible)
                        if leak_actor and entity_id != leak_actor and entity_id in visible else
                        entry_state if entity_id in visible else "")
        # Ownership (焚骨宴 E01 S04-01, 2026-12-04): the screenplay compiler seeded the subject's state from
        # a completion sentence about someone else -- 「CHAR-LIUMAMA=阿拾阿拾背对着门被她带得偏了半步」.
        # A state that opens with another named entity is not this entity's; drop it, and collapse a
        # doubled leading name.
        if explicit and entity_names:
            explicit = collapse_doubled_name(explicit, entity_names)
            owner = state_lead_entity(explicit, entity_names)
            if owner and owner != entity_id:
                explicit = wrong_owner_replacement(role, entity_id, entry_state, visible)
        if explicit:
            states[entity_id] = explicit
        elif entity_id not in visible:
            states[entity_id] = "本首帧不入画；不赋予画内人物的姿态或动作"
        elif actor_entity and entity_id == actor_entity and len(visible) > 1:
            # CREATURE_ACTOR_VISIBLE: a carried previous move (「承上一拍动作：扇面停在半空…」) is someone else's; the
            # creature itself is in frame at the start of its own move (the action-kind line draws the wind-up)
            states[entity_id] = (CREATURE_ACTOR_STANDBY if entry_state.startswith("承上一拍") else entry_state)
        elif len(visible) == 1:
            states[entity_id] = entry_state
        else:
            raise ValueError(f"{shot_id}: ENTITY_ENTRY_STATE_REQUIRED:{entity_id}")
    role["entity_states"] = states
    role["entity_presence"] = presence
    return role


def reference_use_lines(bindings: list[dict[str, Any]], role: dict[str, Any], open_location: bool = False,
                        worn_now: dict[str, Any] | None = None) -> list[str]:
    """The prompt's 参考图N purpose block, numbered over the TRANSMITTED bindings only.  ``worn_now`` = the shot's
    ``wardrobe_state_overrides``: that person's pictures show clothes he is not wearing (WARDROBE_NOW_V1) -- the plate
    was still introduced as what locks his clothes, two lines under the text that says otherwise."""
    reference_lines: list[str] = []
    # Provider reference exclusion: the block numbers and describes only the images actually sent; an
    # excluded binding keeps its spatial authority (ids/coordinates in the text) but is never "参考图N".
    for index, row in enumerate(_pre.transmitted_bindings(bindings), 1):
        binding_role = str(row["role"])
        purpose = {
            "episode_global_space_map": "仅提供全集空间拓扑与地点相对位置",
            "global_space_map": "仅提供本地点的房间/区域拓扑与坐标",
            "subspace_layout": "仅提供本镜机位、轴线、可见固定元素与站位几何",
            "scene": "唯一场景参考位",
            "character": "正面头像：锁定该人物的脸型、五官、发型与年龄（脸以此图为准）",
            "character_reference": "补充视角：配合主参考理解面部几何（同一人）",
            "character_wardrobe": "全身像：仅锁定该人物的服装形制、体型比例与配饰；脸不以此图为准",
            "prop": "仅锁定该道具的形制、材质与尺度",
        }[binding_role]
        if binding_role == "scene" and row.get("kind") == ROOM_KEYFRAME_KIND:
            purpose = ("唯一场景参考位：同一地点，只取地面、地标、固定陈设与光线；图中人物不定义任何人的脸，也不决定本帧站位"
                       if open_location else
                       "唯一场景参考位：同一房间，只取墙面、家具、门窗与灯光；图中人物不定义任何人的脸，也不决定本帧站位")
        elif binding_role == "scene" and (row.get("kind") == ROOM_STILL_KIND or row.get("room_still_pending")):
            purpose = ("唯一场景参考位：同一地点的无人空景，地面、地标、固定陈设与光线以此为准" if open_location
                       else "唯一场景参考位：同一房间的无人空景，墙面、家具、门窗与灯光以此为准")
        if binding_role == "prop" and str((role.get("entity_presence") or {}).get(row["entity_id"]) or "") == "VISIBLE_AND_IDENTITY_LOCKED":
            purpose = "生物：锁定该生物的形貌、体型、毛色与特征（本帧可见）"
        if (worn_now or {}).get(str(row["entity_id"])):
            if binding_role == "character_wardrobe":
                purpose = "全身像：只看该人物的体型、比例与身高；图上的衣服现在没有穿，服装只照【服装锁】画；脸不以此图为准"
            elif binding_role in ("character", "character_reference"):
                purpose += "；图上的衣服现在没有穿，服装只照【服装锁】画"
        # Binding bookkeeping stays out of the provider text so the prompt SHA is
        # stable across the stage-3(a) plate upgrade.
        reference_lines.append(
            f"- 参考图{index} {row['role']} / {row['entity_id']}：{purpose}。"
        )
    return reference_lines


#: <preproduction-dir>/keyframe_redo_revisions.json: shot -> the Q1 findings a keyframe redo corrects (written by
#: nalu_pipeline.s5_keyframe_redo_revisions; owner 2026-12-06, tools/redo_prompt_revision.py)
REDO_REVISIONS_NAME = "keyframe_redo_revisions.json"


def load_redo_revisions(preproduction_dir: Path) -> dict[str, Any]:
    try:
        data = json.loads((Path(preproduction_dir) / REDO_REVISIONS_NAME).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return {str(k): v for k, v in (data.get("shots") or {}).items() if isinstance(v, dict)}


def apply_redo_revision(prompt: str, revision: dict[str, Any] | None) -> str:
    """The keyframe prompt revised by its Q1 findings (a marked correction block, contradicting phrasing removed);
    unchanged without corrections.  Deterministic: every rebuild gives the same bytes."""
    corrections = [c for c in (revision or {}).get("corrections") or [] if isinstance(c, dict) and c.get("sentence")]
    if not corrections:
        return prompt
    from tools import redo_prompt_revision as _rev  # noqa: PLC0415
    return _rev.revise(prompt, corrections, head=_rev.HEAD_ZH)["text"]


_CARRIED_CLAUSE = re.compile(r"承上一拍(?:动作)?[：:][^。]*")


def keyframe_action_kind_line(inputs: Any, shot_id: str, spec: dict[str, Any], entry_state: str) -> str:
    """ACTION_KINDS_V1 (Mac line L03 E01, owner 2026-12-08: the gun / thrown-knife moments played as static
    tableaux): the entry pose of the beat's kind, the injury per the series content_intensity, and the pre-impact
    form for a beat the image provider refused (``<preprod>/action_refusals.json``).  '' for no action.  Never raises."""
    try:
        action = spec.get("action") if isinstance(spec.get("action"), dict) else {}
        listener = action.get("listener_reaction")
        listener = " ".join(str(v) for v in listener.values()) if isinstance(listener, dict) else str(listener or "")
        # the carried 「承上一拍：…」 clause is the PREVIOUS beat's move, done before this frame: it never sets this
        # beat's pose (Mac line L03 E03 S01-03: Crusher's flinch drawn as a knife-throw wind-up)
        own_entry = _CARRIED_CLAUSE.sub("", str(entry_state or ""))
        texts = (str(action.get("primary_action") or ""), own_entry, listener)
        fight = isinstance(action.get("action_beat"), dict) and not str(spec.get("dialogue") or "").strip()
        # a fall / a wound is the shot's RESULT unless the entry itself is already that moment
        kinds = [k for k in _action_kinds.classify(*texts, fight=fight)
                 if k != "fall" or _action_kinds.PATTERNS["fall"].search(entry_state)]
        if not kinds:
            return ""
        refused = _action_kinds.load_refusals(getattr(inputs, "dir", "") or "").get("shots") or {}
        return _action_kinds.keyframe_line(kinds, in_progress=entry_is_in_progress(entry_state),
                                           hit=_action_kinds.has_hit(entry_state),
                                           level=_action_kinds.intensity(getattr(inputs, "contract", None)),
                                           soft=shot_id in refused)
    except Exception:  # noqa: BLE001 - motion words never break a keyframe build
        return ""


#: MOVEMENT_EXCHANGE_V1 (H3 A/B 2026-12-08): the start frame of a movement exchange is the moment BEFORE the move --
#: with a standing pose H3 spent the clip's first seconds getting into the action; on the wind-up it struck at 0.5 s
MOMENT_BEFORE_ZH = ("动作前一刻（交手镜头的起始帧）：画出手前一瞬的起势——出招一方的武器或手已举起、蓄力到位，应招一方已摆出防备姿态；"
                    "接触还没有发生，不画结果。只画一个瞬间；谁拿什么、在哪只手、道具开合与是否戴在脸上，都按本镜开头的状态。")


#: the entry_state of a movement exchange's own keyframe that the writer cut in mid-action
EXCHANGE_ENTRY_ZH = "开场：本镜动作开始前的一瞬，人物、道具、门窗都在下面「起始状态」所写的位置"


def keyframe_entry_state(inputs: Any, shot: dict[str, Any], spec: dict[str, Any]) -> str:
    """The entry_state this keyframe represents: the shot's own, except that a movement exchange's own keyframe is the
    moment BEFORE the move, so a writer's mid-action cut-in there becomes EXCHANGE_ENTRY_ZH (Mac line L03 E02 VU-007:
    「动作进行中：她刚站直，手臂还在往上顶」 against the start state 「Graziana 蹲在桌尾」, gun still in the calf holster --
    the start state leads).  The prompt, prompt_contract.source_action and source_shot_contract all use this value
    (the S5 submitter checks source_action against the prompt)."""
    entry_state = str(shot.get("entry_state") or "").strip()
    if entry_is_in_progress(entry_state) and keyframe_moment_before_line(inputs, shot, spec):
        return EXCHANGE_ENTRY_ZH
    return entry_state


def keyframe_moment_before_line(inputs: Any, shot: dict[str, Any], spec: dict[str, Any]) -> str:
    """The "moment before the move" line for the first shot of a movement exchange ('' otherwise).  Never raises."""
    try:
        from tools import h3_scene_chunk as _hc  # noqa: PLC0415
        if not _hc.exchange_active():
            return ""
        shots = [s for s in ((getattr(inputs, "seedance", None) or {}).get("shots") or []) if isinstance(s, dict)]
        row = {**shot, "prompt_spec": spec} if isinstance(shot, dict) else {"prompt_spec": spec}
        fights = _hc.fight_scene_ids(shots) if shots else set()
        return MOMENT_BEFORE_ZH if _hc.is_movement_shot(row, fights) else ""
    except Exception:  # noqa: BLE001
        return ""


#: EXCHANGE_START_FRAMING (owner 2026-12-09, Mac line L03 E02 S01-01: the start frame of the first exchange showed six
#: people side by side; H3 cannot tell who acts on whom and picks any face to animate).  A movement keyframe with more
#: than this many people frames the exchange pair (+ at most one more) and puts the rest in the background.
EXCHANGE_FRAME_PEOPLE_MAX = 3


def keyframe_exchange_framing_line(inputs: Any, shot: dict[str, Any], spec: dict[str, Any],
                                   blocking_characters: list[dict[str, Any]]) -> str:
    """The composition line of a crowded movement keyframe ('' otherwise): the exchange pair is the subject of a
    medium-wide two-shot with the space between them, at most one more named person beside them, everyone else small
    in the background / at the frame edge.  Nobody leaves the cast (identity plates, Q1 expectations unchanged).
    Never raises."""
    try:
        if not keyframe_moment_before_line(inputs, shot, spec):
            return ""
        people = [(str(r.get("character_id") or ""), str(r.get("character") or r.get("character_id") or ""))
                  for r in blocking_characters or [] if str(r.get("character_id") or "")]
        if len(people) <= EXCHANGE_FRAME_PEOPLE_MAX:
            return ""
        from tools import h3_scene_chunk as _hc  # noqa: PLC0415
        row = {**shot, "prompt_spec": spec}
        pair = [c for c in _hc.exchange_pair([row]) if c in dict(people)][:2]
        if not pair:
            return ""
        names = dict(people)
        text = str((spec.get("action") or {}).get("primary_action") or "") + str(shot.get("entry_state") or "")
        extra = next((cid for cid, name in people if cid not in pair and name and name in text), "")
        front = pair + ([extra] if extra else [])
        rest = [names[c] for c, _ in people if c not in front]
        pair_words = "与".join(names[c] for c in pair)
        return (f"构图（交手起始帧）：{pair_words}是画面主体——中全景，两人同框、之间留出出手的空间"
                + (f"，{names[extra]}在两人旁边" if extra else "")
                + f"；其余在场的人（{'、'.join(rest)}）在后景或画面边缘，体量小、不在两人之间、不挡住两人。")
    except Exception:  # noqa: BLE001 -- composition words never break a keyframe build
        return ""


def keyframe_likeness_lines(bindings: list[dict[str, Any]]) -> list[str]:
    """LIKENESS_GUARD_V1: a character in frame whose name is a famous role / a public figure is an original
    character whose face comes only from its identity reference.  Never raises."""
    out: list[str] = []
    for row in bindings or []:
        try:
            if row.get("role") != "character":
                continue
            name = str(row.get("entity_name") or "").strip()
            if name and _likeness.check(name):
                out.append(f"【原创人物】{name}（{row.get('entity_id')}）是本剧原创人物，脸只按其身份参考图，"
                           "不像任何真实演员、同名角色的扮演者或公众人物。")
        except Exception:  # noqa: BLE001
            continue
    return out


def build_prompt(inputs: Inputs, shot_id: str, bindings: list[dict[str, Any]],
                 character_ids: list[str], decision: dict[str, Any],
                 dropped: list[dict[str, str]]) -> str:
    shot = inputs.shots[shot_id]
    spec = shot.get("prompt_spec") or {}
    sp_task = inputs.subspace_tasks[shot_id]
    subspace = sp_task.get("subspace_layout") or {}
    blocking = sp_task.get("blocking") or {}
    scene_state = spec.get("scene_state") or {}
    design = spec.get("visual_design") or {}
    see = spec.get("visual") if isinstance(spec.get("visual"), dict) else {}
    # STATE_LEDGER (CONTINUITY_V1, owner review 2026-11-30): this shot's START state -- where each prop is (and which
    # places are EMPTY), the door, where each person stands and whom they look at (never the lens)
    ledger = ((spec.get("continuity") or {}).get("state") or {}) if isinstance(spec.get("continuity"), dict) else {}
    start_zh = [str(x) for x in ledger.get("start_zh") or [] if str(x).strip()]
    entry_state = keyframe_entry_state(inputs, shot, spec)
    if not entry_state:
        raise ValueError(f"{shot_id}: entry_state is empty; keyframes have no fallback source")
    visible_contract_ids = [
        str(row.get("character_id") or "")
        for row in (blocking.get("characters") or [])
        if str(row.get("character_id") or "")
    ]
    role = normalize_keyframe_role_semantics(
        pov_insert_role(spec.get("role_semantic_disambiguation") or {},
                        (spec.get("continuity") or {}).get("key_moment") if isinstance(spec.get("continuity"), dict)
                        else None, visible_contract_ids, spec.get("props"), keyframe_entity_names(spec, blocking)),
        shot_id=shot_id,
        entry_state=entry_state,
        visible_contract_ids=visible_contract_ids,
        completion_state=str(shot.get("completion_state") or "").strip(),
        primary_action=str((spec.get("action") or {}).get("primary_action") or "").strip(),
        entity_names=keyframe_entity_names(spec, blocking),
    )

    reference_lines = reference_use_lines(bindings, role, open_place(spec, inputs.contract, shot_id),
                                          worn_now=spec.get("wardrobe_state_overrides"))

    cast_names = [
        f"{row.get('entity_name')}（{row['entity_id']}）"
        for row in bindings if row["role"] == "character"
    ]
    # K075: a person whose face this shot hides has no face plate (build_bindings) but is still allowed
    # in frame, so the clause must name him or the image model is told he may not appear.
    _named = {row["entity_id"] for row in bindings if row["role"] == "character"}
    for _member in spec.get("cast") or []:
        _cid = str(_member.get("character_id") or "")
        if _cid and _cid not in _named and shot_keeps_face_hidden(spec, _cid):
            cast_names.append(f"{_member.get('character') or _cid}（{_cid}）")
            _named.add(_cid)
    prop_names = [
        f"{row.get('entity_name')}（{row['entity_id']}）"
        for row in bindings if row["role"] == "prop"
    ]
    # E05 (2026-09-17): a character-free frame whose props include a creature card (the talking crow)
    # is not an empty frame — the old "无动物；空镜" clause contradicted the prop line and risked an empty
    # thornbush.  Name the prop subjects instead; the pure empty-frame wording stays for prop-less frames.
    visible_creatures = [
        f"{row.get('entity_name')}（{row['entity_id']}）"
        for row in bindings if row["role"] == "prop"
        and str((role.get("entity_presence") or {}).get(row["entity_id"]) or "") == "VISIBLE_AND_IDENTITY_LOCKED"
    ]
    cast_clause = (
        f"本帧允许入画的人物（仅这些，且各只出现一次）：{join(cast_names, '、')}"
        + (f"；另有本帧可见的生物（仅这些，各只出现一次）：{join(visible_creatures, '、')}" if visible_creatures else "")
        # ONE_BODY_PER_SHOT_V1 (Red Chief E01 final review 2026-12-15: a twin driver, a hat that came and went, an
        # eye injury reset between shots): every render style
        + ONE_BODY_ZH
        if cast_names else (
            f"画面内无人物；主体只有上列道具/生物（{join(prop_names, '、')}），各只出现一次，不加任何人物"
            if prop_names else "画面内无人物、无动物；空镜。")
    )
    wardrobe_lines = []
    shot_costume_props = costume_prop_names_zh(inputs.shots[shot_id].get("prompt_spec") or {})
    shot_action = json.dumps((inputs.shots[shot_id].get("prompt_spec") or {}).get("action") or {}, ensure_ascii=False)
    for asset_id in character_ids:
        row = inputs.wardrobe_by_character.get(asset_id) or {}
        if not row:
            continue
        # Authored text first; every null field is skipped (the bible leaves a field
        # null when the authored wardrobe description does not decide it).
        override = ((inputs.shots[shot_id].get("prompt_spec") or {}).get("wardrobe_state_overrides") or {}).get(asset_id)
        if override:
            # per-shot wardrobe STATE authored in the generation contract (e.g. 单衣 before S04)
            # This is the complete authored shot state, not an additive hint.
            # Appending the global condition can reintroduce another scene's
            # injuries or clothing after an explicit scoped replacement.
            parts = [f"【本镜服装状态】{str(override).strip()}"]
            keys = ()
        elif row.get("authored_description"):
            # the authored text already carries layers / fastening / accessory verbatim; the bible's structured
            # garments it does not name are added (WARDROBE_BIBLE_IN_PROMPT_V1, 焚骨宴 E10 素色软衣 / 浅青汗巾)
            try:
                from tools.wardrobe_identity_contract import bible_wardrobe_text  # noqa: PLC0415
            except ModuleNotFoundError:  # pragma: no cover
                from wardrobe_identity_contract import bible_wardrobe_text  # type: ignore  # noqa: PLC0415
            parts = [bible_wardrobe_text(row) or str(row["authored_description"]).strip()]
            keys = (("condition", ""),)
        else:
            parts = []
            keys = (("silhouette", ""), ("outer_layer", "外层"), ("inner_layer", "内层"),
                    ("primary_color", "主色"), ("secondary_color", "辅色"), ("material", ""),
                    ("belt_or_fastening", ""), ("footwear", ""), ("accessory", ""), ("condition", ""))
        for key, prefix in keys:
            value = row.get(key)
            if value:
                parts.append(f"{prefix}{value}")
        if not override:
            # OPTIONAL_GARMENT_RESOLVED_V1 (Red Chief E01 2026-12-15: "软边礼帽不常戴" verbatim in every 服装锁, Sam's
            # hat on / off between keyframes) / WARDROBE_NOT_LEDGER_PROP_V1 (El hombre de España E01: "胸前口袋插一支
            # 黑笔" beside the ledger's PROP-PEN in her hand) -- tools/wardrobe_text.py
            parts = [_wardrobe_text.clean_costume_zh(part, prop_names=shot_costume_props, action_text=shot_action)
                     or part for part in parts]
        wardrobe_lines.append(f"- {row.get('character')}（{asset_id}）：" + "；".join(parts))

    appearance_lines = (appearance_lock_lines(inputs.contract, character_ids)
                        if appearance_lock_active(inputs.episode, shot_id) else [])

    forbidden = list(inputs.visual_culture.get("forbidden_influences") or [])
    # The shot's negative list already re-states the culture contract's
    # forbidden_influences; emit each constraint exactly once.
    negatives = [row for row in (spec.get("negative_prompts") or []) if row not in forbidden]
    if not _render_style.is_anime(getattr(inputs, "render_style", None)):
        # line owner 2026-11-25 (text only, no gate): never forbid a prop this shot needs; a shot with two or more
        # people says "人物数量变化" instead of extra-person negatives; live-action texture negatives appended
        shot_props = [str(row.get(key) or "").strip() for row in [*(blocking.get("props") or []),
                                                                  *(spec.get("props") or [])]
                      if isinstance(row, dict) for key in ("prop", "english_name", "entity_name")]
        shot_props += [str(row.get("entity_name") or "") for row in bindings if row["role"] == "prop"]
        action_text = " ".join([entry_state, str((spec.get("action") or {}).get("primary_action") or "")])
        cast_count = len(cast_names) + sum(1 for line in ots_listener_lines(spec)
                                           if not any(name in line for name in cast_names))
        forbidden = _render_style.filter_negatives(forbidden, prop_names=shot_props, action_text=action_text)
        negatives = _render_style.filter_negatives(negatives, prop_names=shot_props, action_text=action_text,
                                                   multi_person=cast_count >= 2)
        negatives += [term for term in _render_style.TEXTURE_NEGATIVES_ZH if term not in forbidden + negatives]

    # Lighting participants are scoped to this shot's own cast (see
    # tools/lighting_participant_scope.py).  The scene-level line may name the
    # person whose face motivates the light; a shot that does not show that
    # person must not carry the name, or the provider renders them.
    character_name_map: dict[str, str] = {}
    character_label_map: dict[str, str] = {}
    for row in inputs.contract.get("character_entities") or []:
        if not isinstance(row, dict):
            continue
        entity_id = str(row.get("character_id") or row.get("entity_id") or "").strip()
        display = str(row.get("canonical_name") or "").strip()
        if not entity_id:
            continue
        if display:
            character_label_map[entity_id] = display
        for name in [
            str(row.get("canonical_name") or "").strip(),
            *[str(value).strip() for value in row.get("aliases") or []],
        ]:
            if name:
                character_name_map[name] = entity_id
    lighting_scope_shot = {
        "shot_id": shot_id,
        "axis": shot.get("axis"),
        "blocking": shot.get("blocking"),
        "primary_action": (spec.get("action") or {}).get("primary_action"),
        "dialogue": spec.get("dialogue"),
        "cast": (blocking.get("characters") or []),
    }
    scoped_lighting, lighting_scope_removals = scoped_lighting_line(
        str(scene_state.get("lighting") or ""), shot=lighting_scope_shot,
        name_to_entity=character_name_map, entity_label=character_label_map,
    )
    # key_light is the scene line + the culture template, joined by '；'.  Only
    # its first segment is a lighting participant; the template tail names
    # characters in a world-level sense and is left untouched.
    key_light_segments = str(design.get("key_light") or "").split("；")
    if key_light_segments:
        key_light_segments[0], extra = scoped_lighting_line(
            key_light_segments[0], shot=lighting_scope_shot,
            name_to_entity=character_name_map, entity_label=character_label_map,
        )
        for row in extra:
            if row not in lighting_scope_removals:
                lighting_scope_removals.append(row)
    scoped_key_light = "；".join(key_light_segments)
    # Every removal is visible in the build report with the reason: a reviewer
    # has to be able to see that the light lost a name and why, without reading
    # the shot text again.
    for removal in lighting_scope_removals:
        dropped.append({
            "kind": "LIGHTING_PARTICIPANT_SCOPED_TO_SHOT_CAST",
            "shot_id": shot_id,
            **removal,
        })

    place = inputs.place_maps.get(str(sp_task.get("global_space_map_id"))) or {}
    unit = str(((place.get("coordinate_system") or {}).get("unit")) or "meter")
    action_kind_line = keyframe_action_kind_line(inputs, shot_id, spec, entry_state)
    moment_line = keyframe_moment_before_line(inputs, shot, spec)
    if moment_line:
        action_kind_line = (action_kind_line + moment_line) if action_kind_line else moment_line
    likeness_lines = keyframe_likeness_lines(bindings)
    exchange_framing = keyframe_exchange_framing_line(inputs, shot, spec, blocking.get("characters") or [])

    # CAMERA_GRAMMAR_V1 (line owner 2026-10-24, lab Holmes E03-S01-01): the fixed-element requirement is
    # scale-aware.  "All five room fixed elements must appear" on a MEDIUM_CLOSE_UP made the image model
    # draw a wide room with Helen small at the frame edge.  Close scales require none (at most one or two
    # soft behind the person), MEDIUM at most two, wider scales keep the full list.  Unstamped: unchanged.
    framing_rule = keyframe_framing_rule(inputs, shot, spec)
    fixed_elements_line = fixed_elements_prompt_line(framing_rule, join(subspace.get('visible_fixed_element_ids'), '；'))
    eyeline = (keyframe_eyeline(framing_rule, role, spec, visible_contract_ids, inputs.contract)
               if getattr(inputs, "aspect_ratio", "9:16") != "16:9" else
               keyframe_eyeline(framing_rule, role, spec, visible_contract_ids, inputs.contract, aspect="16:9"))

    # Decorative/derived lines are optional: if an authored source string carries
    # an extend-word (持续/保持/连续) the line is dropped and recorded rather than
    # rewritten, because a keyframe prompt must never invite continuation.  Lines
    # that carry the shot's actual authority are required and must be clean.
    anime = _render_style.is_anime(getattr(inputs, "render_style", None))
    look = getattr(inputs, "anime_look", None)
    segments: list[tuple[str, str, bool]] = [
        ("header",
         f"用途：{inputs.episode} 逐镜关键帧（entry_state 首帧）。"
         + _render_style.aspect_header(_render_style.look_text("KEYFRAME_HEADER_STYLE_ZH", look) if anime else
                                       "竖屏 9:16 实拍质感单帧电影画面，",
                                       getattr(inputs, "aspect_ratio", "9:16"))
         + "不是拼贴板、人物设定卡、分镜表、平面图或空间示意图。", True),
        ("slate", f"镜号：{shot_id}｜场：{shot.get('scene_id')}｜视频单元：{decision.get('video_unit_id')}", True),
        ("blank1", "", True),
        ("entry_head", "【entry_state（逐字绑定；本帧唯一允许表现的状态）】", True),
        ("entry_state", entry_state, True),
        ("blank2", "", True),
        ("space_head", "【空间解析顺序（不可跳级）】", True),
        ("space_chain",
         f"{sp_task.get('episode_global_space_map_id')} → {sp_task.get('global_space_map_id')}"
         f" → {subspace.get('subspace_id')} → 人物/道具站位", True),
        ("place",
         f"地点：{((spec.get('space') or {}).get('location'))}｜房间：{sp_task.get('room_id')}"
         f"｜区域：{join(subspace.get('zone_ids'), '、')}", True),
        ("camera_ids",
         f"机位：{sp_task.get('angle_id')}｜轴线：{subspace.get('axis_id')}"
         f"｜银幕方向：{subspace.get('screen_direction')}｜机位坐标：{subspace.get('camera_position')}"
         f"｜机位朝向：{subspace.get('camera_facing')}", True),
        ("fixed_elements", fixed_elements_line, True),
        *([("room_furniture", furniture, False)] if (furniture := room_furniture_line(spec, bindings)) else []),
        ("blank3", "", True),
        ("size_head", "【景别与摄影】", True),
        ("shot_size", f"景别：{shot.get('shot_size')}", True),
        *([("picture_range", f"取景范围：{framing_rule['picture_range_zh']}", True)]
          if framing_rule and framing_rule.get("picture_range_zh") else []),
        ("camera", f"摄影：{spec.get('camera')}", True),
        ("axis", f"轴线声明：{shot.get('axis')}", True),
        # K070: from the policy's active_from_episode (E01 since 2026-11-23) the note is this angle's
        # geometry + this shot's own camera text only; an in-flight episode exempted by the sticky
        # decision keeps the legacy multi-shot angle label byte-for-byte.
        ("authored_camera_note",
         scoped_camera_note(sp_task, subspace, shot, spec)
         if episode_camera_note_scoped(inputs)
         else f"机位说明：{subspace.get('authored_camera_note')}", False),
        ("blank4", "", True),
        ("blocking_head", "【entry 时刻站位（本帧唯一站位依据）】", True),
        ("blocking_characters",
         f"人物：{describe_blocking(blocking.get('characters') or [], 'character_id', 'character')}", True),
        ("blocking_props",
         ("道具：" + (describe_blocking(blocking.get('props') or [], 'prop_id', 'prop') if blocking.get('props')
                     else "无单独站位的道具（人物手中或身边的物件以入画状态描述为准）")), True),
        ("role_semantics", role_semantic_prompt_block(role), True),
        ("cast_clause", cast_clause, True),
        *([("exchange_framing", exchange_framing, False)] if exchange_framing else []),
        *[(f"ots_listener_{index}", line, True) for index, line in enumerate(ots_listener_lines(spec))],
        *([("faces_readable", faces_line, True)] if (faces_line := readable_faces_line(spec, blocking)) else []),
        *([("eyeline", eyeline, True)] if eyeline else []),
        *([("sides", sides_line, True)] if (sides_line := keyframe_sides(spec, visible_contract_ids, inputs.contract)) else []),
        ("scale",
         (f"比例基准：以人物肩宽为真实比例基准；place map "
          if framing_rule and framing_rule["mode"] == "NONE_REQUIRED" else
          f"比例基准：以已声明的可见固定元素与人物肩宽为真实比例基准；place map ")
         + f"{sp_task.get('global_space_map_id')} 的坐标单位为{unit}。", True),
        ("blank5", "", True),
        ("wardrobe_head", "【服装锁】" if wardrobe_lines else "【服装锁】无人物，无需服装锁。", True),
        *[(f"wardrobe_{index}", line, True) for index, line in enumerate(wardrobe_lines)],
        *([("appearance_head", "【外貌锁】脸型、年龄、胡须与体型以此为准，与正面头像一致；服装以【服装锁】为准。", True)]
          + [(f"appearance_{index}", line, True) for index, line in enumerate(appearance_lines)]
          if appearance_lines else []),
        ("blank6", "", True),
        ("state_head", "【场景状态】", True),
        ("time_weather", f"时间：{scene_state.get('time')}｜天气：{scene_state.get('weather')}", True),
        # The lighting line is authored per SCENE and copied into every shot of
        # that scene, but a person named in it is the light's motivation, not
        # this shot's cast.  Carried into a shot that does not show that person
        # — or that explicitly marks them 画外 — it tells the provider to render
        # them, so an empty plate comes back with a face in it.  The scoped line
        # keeps the light and drops only the participant clause; the reason is
        # recorded in lighting_participant_scope.json beside the manifest.
        ("lighting", f"光线：{scoped_lighting}", True),
        ("key_light", f"关键光：{scoped_key_light}", False),
        ("palette", f"主色：{scene_state.get('palette')}", True),
        ("atmosphere", f"空气与质感：{design.get('atmosphere')}", False),
        ("material_detail", f"材质细节：{join(design.get('material_detail'), '、')}", False),
        ("depth_layers", f"纵深层次：{join(design.get('depth_layers'), '｜')}", False),
        # E27 脑补 (screenplay @see): the stakes made visible (the scene's first shot) and the environment's sensory
        # state -- static facts the still may show; a line with an extend-word or an action leak is dropped
        *([("see_stakes", f"看得见的处境：{see['stakes']}", False)] if see.get("stakes") else []),
        *([("continuity_start", "起始状态（逐项照画，人物侧身朝向所看的人或物、不看镜头）：" + "；".join(start_zh), True)]
          if start_zh else []),
        *([("see_environment", f"环境细节：{see['environment']}", False)] if see.get("environment") else []),
        # ACTION_KINDS_V1: an action beat's entry pose of its kind (gun / thrown / blade / hand / energy / fall);
        # optional -- a line that would leak the action or its result is dropped by the checks below
        *([("action_kind", action_kind_line, False)] if action_kind_line else []),
        *[(f"likeness_{index}", line, False) for index, line in enumerate(likeness_lines)],
        ("blank7", "", True),
        ("reference_head", "【参考图用途（逐张，不得越权）】", True),
        *[(f"reference_{index}", line, True) for index, line in enumerate(reference_lines)],
        ("reference_note",
         (("承担空间位的是本地渲染的俯视拓扑图，只作空间几何依据；scene 位是同一地点的画面，地面、地标、固定陈设与光线照它画；"
           if open_place(spec, inputs.contract, shot_id) else
           "承担空间位的是本地渲染的俯视拓扑图，只作空间几何依据；scene 位是同一房间的画面，墙面、家具、门窗与灯光照它画；")
          if scene_is_room_picture(bindings) else "承担空间与 scene 位的都是本地渲染的俯视拓扑图，只作空间几何依据；")
         + "不得把图中的线条、标注、网格、图例或任何文字画进正片。", True),
        ("blank8", "", True),
        ("visual_culture", visual_culture_block(
            inputs.visual_culture, exterior=_is_exterior(inputs, shot),
            shot_scale=shot.get("shot_size") or (spec.get("camera_plan") or {}).get("shot_scale"),
            people=bool(cast_names), aspect=getattr(inputs, "aspect_ratio", "9:16")), True),
        ("blank9", "", True),
        ("hard_head", "【本帧硬约束】", True),
        ("hard_entry", f"画面只表现上面的 entry_state：{entry_state}", True),
        ("hard_no_completion", hard_no_completion_line(entry_state), True),
        ("hard_cast", "未列入允许入画名单的人物、动物不得出现；不得增删、合并或复制人物。", True),
        ("hard_realism", grounding_line(
            _render_style.look_text("KEYFRAME_HARD_STYLE_ZH", look) if anime else
            "真实透视、人物脚底落地、可信人体解剖与真实材质；单帧静止画面，无运动模糊特效。",
            airborne_text(shot, spec, entry_state)).replace(
                "人物脚底落地", "人物重心落稳" if (framing_rule or {}).get("frame_edge_zh") else "人物脚底落地"), True),
        ("blank10", "", True),
        ("negative_head", "【严格禁止】", True),
        ("negatives", join(forbidden + negatives, "；"), True),
        *([("frame_edge_head", "【取景（和上文冲突时以这里为准）】", True), ("frame_edge", edge_line, True)]
          if (edge_line := frame_edge_line(framing_rule, len(visible_contract_ids))) else []),
        ("blank11", "", True),
    ]

    completion = str(shot.get("completion_state") or "").strip()
    # A still may carry the entry state only.  The authored primary_action is the
    # motion between entry and completion, so quoting it into an image prompt
    # invites the model to render the action already under way.
    primary_action = str((spec.get("action") or {}).get("primary_action") or "").strip()
    lines: list[str] = []
    for name, text, required in segments:
        reason = ""
        # ``entry_state`` is a frozen source-frame description.  It may use
        # aspect words such as "持续悬着" to describe the pose at the cut;
        # those words are forbidden in motion/action clauses because they
        # flatten movement, but rejecting them here makes valid v4 contracts
        # impossible to compile.  Keep the verbatim entry state and continue
        # rejecting the same words everywhere else.
        # Clothing/appearance contracts use words such as “保持整洁” as
        # static preservation constraints; they do not ask the image model to
        # extend a motion.  Do not reject those authored wardrobe lines.
        static_contract = name.startswith("wardrobe_") or name == "wardrobe_head"
        word = None if name in {"entry_state", "role_semantics"} or static_contract else has_forbidden_word(text)
        if word and entry_state and entry_state in text:
            # Hard-entry restatements intentionally quote the same frozen
            # source state; only inspect the wrapper text for motion leakage.
            word = has_forbidden_word(text.replace(entry_state, ""))
        if word:
            reason = f"FORBIDDEN_EXTEND_WORD:{word}"
        elif completion and completion in text:
            reason = "COMPLETION_STATE_LEAK"
        elif primary_action and primary_action in text:
            reason = "PRIMARY_ACTION_LEAK"
        if reason:
            if required:
                raise ValueError(
                    f"{shot_id}: required prompt segment '{name}' violates the entry-only "
                    f"contract ({reason}); the authored source must be corrected upstream"
                )
            dropped.append({"shot_id": shot_id, "segment": name, "reason": reason})
            continue
        lines.append(text)
    prompt = "\n".join(lines)
    # Role semantics is a static identity/lip-ownership contract.  Its state
    # values may quote the frozen entry state and its phrase "保持闭口" is not
    # an instruction to extend motion.  Exclude this exact machine block from
    # the motion-word scan while retaining the scan for every authored segment.
    prompt_without_entry = prompt.replace(entry_state, "").replace(
        role_semantic_prompt_block(role), ""
    ).replace("保持闭口", "").replace(
        # NON_ACTOR_END_STATE is a machine-generated standby-entity contract for non-performing
        # cast members (defined in every episode builder as the entity_states value for characters
        # who are present but not the primary actor).  It is a static presence constraint, not a
        # motion extension, so 「保持」 there must not fail the keyframe forbidden-word scan.
        "保持已声明站位与出入画状态，闭口，不执行主动作，不接管其他实体动作", ""
    )
    # Wardrobe contracts may legitimately say “保持自然比例/颜色”等静态
    # 保持约束；exclude those lines from the motion-extension scan as well.
    for wardrobe_line in wardrobe_lines + appearance_lines:
        prompt_without_entry = prompt_without_entry.replace(wardrobe_line, "")
    for word in FORBIDDEN_EXTEND_WORDS:
        if word in prompt_without_entry:
            pos = prompt_without_entry.find(word)
            raise ValueError(
                f"{shot_id}: compiled prompt contains the forbidden extend-word 「{word}」 "
                f"near={prompt_without_entry[max(0, pos-60):pos+100]}"
            )
    if completion and completion in prompt:
        raise ValueError(f"{shot_id}: compiled prompt leaks completion_state")
    if primary_action and primary_action in prompt:
        raise ValueError(f"{shot_id}: compiled prompt leaks primary_action")
    if entry_state not in prompt:
        raise ValueError(f"{shot_id}: compiled prompt does not carry entry_state verbatim")
    return prompt


# --------------------------------------------------------------------------- #
# task compilation
# --------------------------------------------------------------------------- #

def _space_scene_override(sp_task: dict[str, Any]) -> dict[str, str]:
    """A cross-cut shot's ``space_scene_id`` (contract.shot_scene_overrides) from the locked subspace task.

    tools/global_space_layout_gate.py selects the scene mapping by ``space_scene_id or scene_id``; the
    room/zone copied above already belong to the override scene, so dropping it failed SCENE-AUTHORITY-LOCK
    (field E06 2026-11-12: three shots placed in E06-S05's space).
    """
    value = str(sp_task.get("space_scene_id") or "")
    return {"space_scene_id": value} if value else {}


def compile_task(inputs: Inputs, decision: dict[str, Any], prompt_dir: Path,
                 keyframe_dir: Path, gate_ref: str, model: str, resolution: str,
                 dropped: list[dict[str, str]], task_version: str = "V1") -> dict[str, Any]:
    shot_id = decision["shot_id"]
    shot = inputs.shots[shot_id]
    spec = shot.get("prompt_spec") or {}
    sp_task = inputs.subspace_tasks[shot_id]
    action = spec.get("action") or {}
    task_key = f"{shot_id}-KEYFRAME-{task_version}"
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]*", task_key):
        raise ValueError(f"{shot_id}: task_key is not a portable identifier")
    bindings, character_ids, prop_ids = build_bindings(inputs, shot_id, gate_ref)
    entry_state = keyframe_entry_state(inputs, shot, spec)  # the prompt, source_action and source contract agree
    # K059 identity chain fix: supplement pose references BEFORE building the prompt,
    # so the reference-use section lists them.
    from tools.identity_pose_reference import supplement_pose_references
    bindings, pose_reference_report = supplement_pose_references(
        bindings, inputs.asset_library, entry_state, limit=REFERENCE_TOTAL_MAX
    )
    role = normalize_keyframe_role_semantics(
        pov_insert_role(spec.get("role_semantic_disambiguation") or {},
                        (spec.get("continuity") or {}).get("key_moment") if isinstance(spec.get("continuity"), dict)
                        else None, character_ids, spec.get("props"), keyframe_entity_names(spec)),
        shot_id=shot_id,
        entry_state=entry_state,
        visible_contract_ids=character_ids,
        completion_state=str(shot.get("completion_state") or "").strip(),
        primary_action=str((spec.get("action") or {}).get("primary_action") or "").strip(),
        entity_names=keyframe_entity_names(spec),
    )
    # Provider reference exclusion (device …1324 E01 S5, 2026-11-06): a declared non-identity file the
    # provider deterministically refuses stays in reference_bindings as authority (transmitted: false)
    # and is left out of the provider array, the @图片N labels and the reference-use block.
    bindings, reference_exclusions = _pre.apply_exclusions(
        bindings, getattr(inputs, "provider_reference_exclusions", None), task_key=task_key)
    prompt = build_prompt(inputs, shot_id, bindings, character_ids, decision, dropped)
    prompt = apply_redo_revision(prompt, (getattr(inputs, "redo_revisions", None) or {}).get(shot_id))
    # READABLE_FACE_PRECHECK_V1: free text check before the paid image call (rewrite or advisory, never a gate)
    prompt, face_precheck = readable_face_precheck(prompt, spec, sp_task.get("blocking") or {}, bindings, task_key)
    anime = _render_style.is_anime(getattr(inputs, "render_style", None))
    identity_sequence, identity_transport, prompt = compile_labeled_flat_identity_transport(
        task_key, _pre.transmitted_bindings(bindings), prompt,
        **({"output_identity_verification_method": _render_style.VLM_IDENTITY_METHOD} if anime else {}),
    )
    # Protected identity/spatial bindings may prevent cap_non_character_bindings
    # from reaching its target. Never serialize an unsupported provider request.
    from tools.submit_giggle_image_manifest import validate_reference_count
    validate_reference_count({
        "task_key": task_key,
        "reference_images": stable_unique([str(row["path"]) for row in identity_sequence]),
    })
    bound_character_ids = [
        str(row.get("entity_id") or "") for row in bindings
        if row.get("role") == "character" and str(row.get("entity_id") or "")
    ]
    bound_prop_ids = [
        str(row.get("entity_id") or "") for row in bindings
        if row.get("role") == "prop" and str(row.get("entity_id") or "")
    ]
    # Background cast remains in the authored blocking/visible-character
    # contract, but when its face plate is intentionally omitted to stay
    # within the provider transport cap it must not be presented as a
    # canonical identity authority requirement.  This is explicit data, not
    # an inferred provider/model decision.
    bound_character_set = set(bound_character_ids)
    identity_authority_exempt_character_ids = sorted(
        set(character_ids) - bound_character_set
    )
    library_assets = inputs.asset_library.get("assets") or {}
    character_catalog = [
        {"entity_id": key, **(value if isinstance(value, dict) else {})}
        for key, value in (library_assets.get("characters") or {}).items()
    ]
    prop_catalog = [
        {"entity_id": key, **(value if isinstance(value, dict) else {})}
        for key, value in (library_assets.get("props") or {}).items()
    ]
    provider_scope = build_provider_scope_projection(
        visible_character_ids=bound_character_ids, visible_prop_ids=bound_prop_ids,
        episode_character_catalog=character_catalog,
        episode_prop_catalog=prop_catalog,
        reference_images=[row for row in identity_sequence if str(row.get("role")) == "character"],
        scene_domain=f"QINGSHAN_{inputs.episode}",
        location_ids=[str(shot.get("scene_id") or "")],
    )
    prompt_dir.mkdir(parents=True, exist_ok=True)
    prompt_path = prompt_dir / f"{task_key}.txt"
    prompt_path.write_text(prompt, encoding="utf-8")

    # entry_state is the authored action this still is allowed to represent.
    # completion_state is deliberately never used as the contract source.
    source_action = entry_state
    reference_images = stable_unique([str(row["path"]) for row in identity_sequence])

    spatial_continuity = {
        "mode": "SAME_SPACE_CONTINUOUS",
        "policy_source": "PER_UNIT_SCRIPT_CONTENT",
        "anchor_scope": "LOCKED_EPISODE_PLACE_SUBSPACE_ENTRY_STATE_KEYFRAME",
        "scene_id": str(shot.get("scene_id")),
    }
    prompt_contract = {
        "schema": "qingshan.image_prompt_contract.v2",
        "status": "PASS",
        "shot_id": shot_id,
        "source_script_sha256": inputs.contract_sha256,
        "source_action": source_action,
        "source_action_sha256": sha256_text(source_action),
        "keyframe_source": "entry_state",
        "completion_state_used": False,
        "visible_characters": list(character_ids),
        "visible_character_names": [
            str(row.get("entity_name")) for row in bindings if row["role"] == "character"
        ],
        "canonical_props": list(prop_ids),
        "character_binding_mode": "EXPLICIT_VISIBLE_CHARACTERS",
        # Keep the semantic bindings in the spatial-authority order required
        # by SCENE-AUTHORITY-LOCK.  The provider-flat identity-first transport
        # is carried separately in identity_reference_transport.
        "reference_bindings": bindings,
        "spatial_continuity": spatial_continuity,
        "failures": [],
    }
    if reference_exclusions:
        prompt_contract["provider_reference_exclusions"] = reference_exclusions

    source_shot_contract = {
        key: value
        for key, value in (sp_task.get("source_shot_contract") or {}).items()
        if key != "completion_state"
    }
    source_shot_contract["entry_state"] = entry_state
    source_shot_contract["keyframe_source"] = "entry_state"

    task: dict[str, Any] = {
        "task_key": task_key,
        "shot_id": shot_id,
        "scene_id": str(shot.get("scene_id")),
        "video_unit_id": decision.get("video_unit_id") or None,
        "episode": inputs.episode,
        "tool_type": "image_generation",
        "image_purpose": "SHOT_KEYFRAME",
        "spatial_layout_stage": "SHOT_KEYFRAME",
        "media_stage": "KEYFRAME",
        "model": model,
        "aspect_ratio": getattr(inputs, "aspect_ratio", "9:16"),
        "resolution": resolution,
        "source_script_sha256": inputs.contract_sha256,
        "prompt_file": str(prompt_path),
        "prompt_sha256": sha256_text(prompt),
        "prompt_contract": prompt_contract,
        "identity_reference_transport": identity_transport,
        **({"render_style": _render_style.ANIME} if anime else {}),
        "provider_scope_projection": provider_scope,
        "visual_culture_contract": {
            **deepcopy(inputs.visual_culture),
            "schema": "qingshan.visual_culture_contract.v1",
            "status": "LOCKED",
            "decision_owner": "WRITER_DIRECTOR",
            "source_ref": "E59_GENERATION_CONTRACT_v1.json#visual_culture_contract",
            "forbidden_influences": list(dict.fromkeys(
                list(inputs.visual_culture.get("forbidden_influences") or [])
                + ["欧洲中世纪骑士", "西式板甲", "黑金奇幻"]
            )),
        },
        "role_semantic_disambiguation": deepcopy(role),
        "spatial_continuity": spatial_continuity,
        # spatial authority chain, copied verbatim from the locked subspace plan
        "episode_global_space_map_id": sp_task.get("episode_global_space_map_id"),
        "global_space_map_id": sp_task.get("global_space_map_id"),
        "room_id": sp_task.get("room_id"),
        "zone_id": sp_task.get("zone_id"),
        "angle_id": sp_task.get("angle_id"),
        "resolution_order": list(RESOLUTION_ORDER),
        "subspace_layout": deepcopy(sp_task.get("subspace_layout")),
        "blocking": deepcopy(sp_task.get("blocking")),
        "space_chain_id": sp_task.get("space_chain_id"),
        **_space_scene_override(sp_task),
        # entry-only keyframe contract (tools/keyframe_entry_state_gate.py)
        "pipeline_rectification_version": "E51_V1",
        "source_shot_contract": source_shot_contract,
        "target_completion_state": {
            "state_delta_dimensions": list(action.get("state_delta_dimensions") or []),
            "state_delta_evidence": deepcopy(action.get("state_delta_evidence") or {}),
            "note": "Retained outside source_shot_contract purely for the entry/exit distinctness check; never sent to the provider.",
        },
        "reference_bindings": bindings,
        "reference_image_sequence": identity_sequence,
        "identity_pose_reference_review": pose_reference_report,
        "reference_images": reference_images,
        "visible_characters": list(character_ids),
        "canonical_characters": list(character_ids),
        "identity_authority_exempt_character_ids": identity_authority_exempt_character_ids,
        "canonical_props": list(prop_ids),
        "require_semantic_anchor_evidence": True,
        "keyframe_decision": {
            "decision": decision["decision"],
            "novelty_classes": decision.get("novelty_classes") or [],
            "policy": "SEMANTIC_NOVELTY_ONLY_WITH_CROSS_EPISODE_REUSE",
        },
        "output_contract": {
            "expected_output_path": str(keyframe_dir / f"{shot_id}-keyframe-{task_version.lower()}.png"),
            "naming_contract": "{shot_id}-keyframe-v{N}.png",
            "consumer": "build_video_unit_anchor_plan.py glob f'{shot_id}-keyframe-v*.png'",
        },
        "status": "READY_TO_SUBMIT",
        "provider_post_allowed": False,
        "maximum_new_submissions": 1,
    }
    if reference_exclusions:
        task["provider_reference_exclusions"] = reference_exclusions
    if face_precheck:
        task["readable_face_precheck"] = face_precheck

    def describe(row: dict[str, Any]) -> dict[str, Any]:
        return {
            "role": row["role"], "entity_id": row["entity_id"],
            "binding_status": row["binding_status"],
            "awaited_path": row.get("awaited_path") or row["path"],
            "awaited": row.get("awaited"),
        }

    # A PENDING identity/prop plate blocks precheck.  A scene binding served by
    # the shot's own rendered topology plate does not block anything: the file
    # exists and its SHA verifies; it is only marked so the stage-3(a) LOC plate
    # can replace it later.
    pending = [row for row in bindings if row.get("binding_status") == "PENDING_ASSET_LIBRARY_ARTIFACT"]
    deferred = [row for row in bindings if row.get("binding_status") == "FALLBACK_LOCAL_TOPOLOGY_RENDER"]
    task["pending_bindings"] = [describe(row) for row in pending]
    task["deferred_binding_upgrades"] = [describe(row) for row in deferred]
    if pending:
        task["blocking_note"] = (
            "PENDING_ASSET_LIBRARY_ARTIFACTS: "
            + ", ".join(sorted({row["entity_id"] for row in pending}))
            + ". submit_giggle_image_manifest.validate_task will FAIL until stage 3(a) "
            "registers these plates (qa.status PASS + byte-verifiable file)."
        )
    return task


def task_is_fully_bound(task: dict[str, Any]) -> bool:
    """True when every binding names a file that exists with a verified SHA."""
    return not task.get("pending_bindings")


# --------------------------------------------------------------------------- #
# manifest
# --------------------------------------------------------------------------- #

def build_manifest(inputs: Inputs, tasks: list[dict[str, Any]], keyframe_dir: Path,
                   model: str, resolution: str, subset_mode: bool) -> dict[str, Any]:
    return {
        "schema": SCHEMA_MANIFEST,
        "episode": inputs.episode,
        "batch_id": f"{inputs.episode}-SHOT-KEYFRAME-V1" + ("-SUBSET-EXISTING-BINDINGS" if subset_mode else ""),
        "purpose": (
            f"{inputs.episode} per-shot entry_state keyframes (stage 3(b)). "
            "Selected by the semantic-novelty keyframe policy, not one per editorial shot."
        ),
        "provider": "giggle",
        "model": model,
        "aspect_ratio": getattr(inputs, "aspect_ratio", "9:16"),
        "resolution": resolution,
        "machine_gate_reports": inputs.gate_report_refs(),
        "episode_global_space_map_ref": engine_relative(inputs.authority_path, inputs.engine_root),
        "global_space_map_gate_required": True,
        "global_space_map_gate_note": (
            "Shot-keyframe batch: every task carries the full "
            "episode-map -> place-map -> subspace -> blocking chain, so the gate is mandatory."
        ),
        "keyframe_policy": {
            "mode": "SEMANTIC_NOVELTY_ONLY_WITH_CROSS_EPISODE_REUSE",
            "one_keyframe_per_editorial_shot_forbidden": True,
            "policy_source": "tools/production_efficiency_contract.py keyframe_policy",
        },
        "keyframe_source_contract": {
            "source": "entry_state",
            "completion_state_forbidden": True,
            "forbidden_entry_words": list(FORBIDDEN_EXTEND_WORDS),
            "gate": "tools/keyframe_entry_state_gate.py",
        },
        "output_contract": {
            "keyframe_dir": str(keyframe_dir),
            "flat_dir": True,
            "naming_contract": "{shot_id}-keyframe-v{N}.png",
            "consumer": "build_video_unit_anchor_plan.py",
            "expected_filenames": [
                Path(str((task.get("output_contract") or {}).get("expected_output_path") or "")).name
                for task in tasks
            ],
        },
        "subset_mode": "EXISTING_BINDINGS_ONLY" if subset_mode else "FULL_EPISODE",
        "provider_post_allowed": False,
        "maximum_new_submissions": 0,
        "authorization_ref": "",
        "paid_submission_prerequisites": [
            "Stage 3(a) character/prop plates LOCKED with qa.status PASS in the asset library.",
            "Set provider_post_allowed=true and maximum_new_submissions>=len(selected tasks).",
            "Materialize authorization_ref from the validated private line-owner order.",
            "Register exactly one GIGGLE-REROLL-COST-GUARD report whose reviewed_manifest_sha256 "
            "equals this manifest file's sha256 (submit_giggle_image_manifest.validate_submission_authority).",
            "Every task must be status READY_TO_SUBMIT with provider_post_allowed=true and maximum_new_submissions==1.",
        ],
        "consumer_contract": {
            "purpose": "EXACT_SHA_KEYFRAME_VIDEO_SUBMIT_ADMISSION",
            "one_independent_task_per_selected_shot": True,
            "q1_admission_required_after_harvest": (
                "ADMITTED or ADMITTED_WITH_P2 with downstream_status ADMITTED_FOR_VIDEO_SUBMIT"
            ),
        },
        "task_count": len(tasks),
        "tasks": tasks,
        "blocked_tasks": [],
        "reference_policy": {"authority": "ENGINE_REFERENCE_POLICY_FACE_FIRST_V1", "face_view_first": CHARACTER_FACE_VIEW,
                             "wardrobe_view": CHARACTER_WARDROBE_VIEW, "non_character_reference_max": NON_CHARACTER_REFERENCE_MAX,
                             "reference_total_max": REFERENCE_TOTAL_MAX, "drop_order": NON_CHARACTER_DROP_ORDER},
        "reference_cap_report": getattr(inputs, "reference_cap_report", {}) or {},
        "wardrobe_policy_report": getattr(inputs, "wardrobe_policy_report", {}) or {},
        "generated_by": "runtime/tools/build_keyframe_manifest.py",
        "generated_at": utc_now(),
        **provider_reference_exclusion_summary(inputs, tasks),
    }


def provider_reference_exclusion_summary(inputs: Inputs, tasks: list[dict[str, Any]]) -> dict[str, Any]:
    """Manifest/report block for a declared provider reference exclusion; {} (byte-identical) without one."""
    declaration = getattr(inputs, "provider_reference_exclusions", None)
    if not declaration:
        return {}
    by_task = {str(task["task_key"]): [
        {"role": row.get("role"), "entity_id": row.get("entity_id"), "sha256": row.get("sha256"),
         "reason": row.get("reason")} for row in task.get("provider_reference_exclusions") or []]
        for task in tasks if task.get("provider_reference_exclusions")}
    return {"provider_reference_exclusions": {
        "schema": _pre.SCHEMA,
        "declaration_ref": declaration.get("_source_path"),
        "declaration_sha256": declaration.get("_source_sha256"),
        "declared": [{k: entry.get(k) for k in ("asset_id", "sha256", "path", "role", "reason", "declared_by", "declared_at")}
                     for entry in declaration.get("exclusions") or []],
        "tasks_affected": len(by_task),
        "by_task": by_task,
        "rule": "excluded files keep their spatial authority in reference_bindings (transmitted: false); "
                "the provider array, @图片N labels and the reference-use block cover transmitted files only",
    }}


# --------------------------------------------------------------------------- #
# credits
# --------------------------------------------------------------------------- #

def credit_estimate(engine_root: Path, task_count: int) -> dict[str, Any]:
    """Report how per-image credits are knowable, without inventing a number.

    Searched: configs/IMAGE_MODEL_CAPABILITY_REGISTRY_v1.json,
    configs/reroll_cost_guard_policy_v1_20260716.json, tools/giggle_api_client.py,
    tools/giggle_credit_statements.py and every tools/*credit* module.  None of
    them carries a per-image price.  Credits are only observable after the fact
    from the provider ledger.
    """
    probes = {
        "configs/IMAGE_MODEL_CAPABILITY_REGISTRY_v1.json": "no price/credit field; capability + provider limits only",
        "configs/reroll_cost_guard_policy_v1_20260716.json": "attempt caps and fractions only; no unit price",
        "tools/giggle_api_client.py": "transport only; no price table",
        "tools/giggle_credit_statements.py": (
            "reads /api/v1/payment/credit-statements after submission and divides the "
            "batch total by the successful item count (per_item is derived, never declared)"
        ),
    }
    missing = [name for name in probes if not (engine_root / name).is_file()]
    return {
        "planned_credits": "unknown_not_in_registry",
        "planned_image_task_count": task_count,
        "reason": (
            "No per-image credit constant exists in any engine registry or tool. "
            "Giggle credits for an image task are only knowable post-hoc from "
            "/api/v1/payment/credit-statements (giggle_credit_statements.reconcile_rows), "
            "which requires a real paid POST and GIGGLE_API_KEY. No number is invented here."
        ),
        "sources_probed": probes,
        "sources_missing": missing,
        "credit_discovery_route": (
            "after an authorized paid submit, submit_giggle_image_manifest writes "
            "<out>_credit_statement.json; charged_credits / successful_count yields the per-image rate"
        ),
    }


# --------------------------------------------------------------------------- #
# precheck
# --------------------------------------------------------------------------- #

def run_precheck(python: Path, engine_root: Path, manifest_path: Path, out_path: Path,
                 task_keys: list[str] | None = None) -> dict[str, Any]:
    submitter = engine_root / "tools/submit_giggle_image_manifest.py"
    if not submitter.is_file():
        return {"status": "SKIPPED", "reason": f"submitter not found: {submitter}"}
    command = [
        str(python), str(submitter),
        "--manifest", str(manifest_path),
        "--out", str(out_path),
        "--precheck-only",
    ]
    for key in task_keys or []:
        command += ["--task-key", key]
    environment = dict(os.environ)
    environment.pop("GIGGLE_API_KEY", None)
    completed = subprocess.run(
        command, cwd=str(engine_root), env=environment,
        capture_output=True, text=True, check=False,
    )
    report: dict[str, Any] = {
        "command": command,
        "cwd": str(engine_root),
        "returncode": completed.returncode,
        "stdout": completed.stdout.strip(),
        "stderr_tail": completed.stderr.strip().splitlines()[-4:] if completed.stderr.strip() else [],
        "report_path": str(out_path),
    }
    if out_path.is_file():
        try:
            written = load_json(out_path)
            report["summary"] = {
                key: written.get(key)
                for key in ("status", "submitted", "precheck_pass", "failed")
            }
        except json.JSONDecodeError:
            report["summary"] = None
    report["status"] = "PASS" if completed.returncode == 0 else "FAIL"
    return report


def precheck_each_task(python: Path, engine_root: Path, manifest_path: Path,
                       out_dir: Path, tasks: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Precheck one task at a time so every failure is attributed to its shot."""
    rows: list[dict[str, Any]] = []
    out_dir.mkdir(parents=True, exist_ok=True)
    for task in tasks:
        key = str(task["task_key"])
        result = run_precheck(
            python, engine_root, manifest_path, out_dir / f"precheck_{key}.json", [key],
        )
        error = ""
        for line in reversed(result.get("stderr_tail") or []):
            if "Error" in line or "error" in line:
                error = line.strip()
                break
        rows.append({
            "task_key": key,
            "shot_id": task["shot_id"],
            "status": "PASS" if result["status"] == "PASS" else "FAIL",
            "error": error,
            "pending_bindings": [row["entity_id"] for row in task.get("pending_bindings") or []],
        })
    return rows


# --------------------------------------------------------------------------- #
# main
# --------------------------------------------------------------------------- #

CUT_TRANSITION_MODES = {"MOTIVATED_CUT", "REACTION_CUT", "MATCH_CUT", "HARD_CUT"}


def _authored_cut(contract: dict[str, Any], prev_last: str, first: str) -> bool:
    """CAMERA_GRAMMAR_V1: the writer authored a cut, or the scene changes, between these two shots."""
    shots = {str(s.get("shot_id")): s for s in contract.get("shots") or []}
    if str((shots.get(prev_last) or {}).get("scene_id")) != str((shots.get(first) or {}).get("scene_id")):
        return True
    return any(str(r.get("from_shot_id")) == prev_last and str(r.get("to_shot_id")) == first
               and str(r.get("transition_mode") or "").upper() in CUT_TRANSITION_MODES
               for r in contract.get("internal_transition_authoring") or [])


MONOLOGUE_REUSE_MODE = "MONOLOGUE_SAME_SETUP_KEYFRAME_REUSE"


def monologue_keyframe_reuse(inputs: "Inputs", decisions: list[dict[str, Any]], *,
                             camera_grammar: bool | None = None) -> list[dict[str, Any]]:
    """CAMERA_GRAMMAR_V1 (owner 2026-11-01, lab E12 long take): a speaking unit that continues the same speaker's
    earlier take after a cutaway (grouping ``same_setup_as_unit``) starts from that take's keyframe -- the SAME
    camera setup, no new paid image.  Its opener row becomes a reuse of the earlier unit's opener keyframe
    (nalu_pipeline.materialise_monologue_reuse_keyframes copies the bytes at S5).  Only when that opener gets a
    keyframe of its own (NEW, or itself such a reuse); a tail-derived (D-68) opener stays as it is.  Rows are
    updated in place; returns the changed rows."""
    if camera_grammar is None:
        try:
            from tools.camera_grammar_policy import active
            camera_grammar = active(inputs.contract, episode=inputs.episode)
        except ImportError:
            camera_grammar = False
    if not camera_grammar:
        return []
    units = {str(u.get("unit_id")): u for u in (inputs.grouping_plan.get("units") or [])}
    by_shot = {str(row.get("shot_id")): row for row in decisions}
    changed: list[dict[str, Any]] = []
    for unit in inputs.grouping_plan.get("units") or []:
        earlier = units.get(str(unit.get("same_setup_as_unit") or ""))
        shots = [str(s) for s in unit.get("editorial_shot_ids") or []]
        if not earlier or not shots:
            continue
        row = by_shot.get(shots[0])
        source_row = by_shot.get(str((earlier.get("editorial_shot_ids") or [""])[0]))
        if not row or not source_row or row.get("decision") != "NEW_KEYFRAME":
            continue
        if source_row.get("decision") == "NEW_KEYFRAME":
            source = str(source_row["shot_id"])
        elif source_row.get("reuse_mode") == MONOLOGUE_REUSE_MODE:
            source = str(source_row.get("reuse_source") or "")
        else:
            continue
        if not source:
            continue
        row.update({
            "decision": "REUSE_NO_NEW_KEYFRAME",
            "reuse_mode": MONOLOGUE_REUSE_MODE,
            "reuse_source": source,
            "reuse_source_unit_id": str(earlier.get("unit_id")),
            "superseded_novelty_classes": row.get("novelty_classes") or [],
            "novelty_classes": [],
            "policy_basis": "CAMERA_GRAMMAR_V1 monologue group: same speaker, same locked setup after a cutaway",
            "reuse_materialization": f"COPY_EXACT_SHA_BYTES_FROM_SOURCE_KEYFRAME_INTO_{shots[0]}-keyframe-v1.png",
        })
        changed.append(row)
    return changed


def derived_opener_shot_ids(inputs: "Inputs", *, camera_grammar: bool | None = None) -> set[str]:
    """First shots of units whose opening_anchor_contract.source is CONTINUITY_DERIVED_KEYFRAME (D-68).

    CAMERA_GRAMMAR_V1 (2026-10-22): for a contract under the policy, a unit whose incoming boundary is an
    authored cut or a scene change keeps its own keyframe, so a scripted cut reads as a cut, not a drift
    from the previous tail.  Contracts outside the policy keep D-68 unchanged."""
    if camera_grammar is None:
        try:
            from tools.camera_grammar_policy import active
            camera_grammar = active(inputs.contract, episode=inputs.episode)
        except ImportError:
            camera_grammar = False
    try:
        plan = load_json(inputs.grouping_plan_path)
        anchors = inputs.anchor_plan
    except Exception:  # noqa: BLE001
        return set()
    units = plan.get("units") or []
    first = {str(u.get("unit_id")): str((u.get("editorial_shot_ids") or [""])[0]) for u in units}
    last_of_previous = {str(cur.get("unit_id")): str((prev.get("editorial_shot_ids") or [""])[-1])
                        for prev, cur in zip(units, units[1:])}
    cast = {str(sh.get("shot_id")): frozenset(str(c.get("character_id") or "") for c in
                                              ((sh.get("prompt_spec") or {}).get("cast") or []))
            for sh in (inputs.contract.get("shots") or [])}
    out = set()
    for row in anchors.get("units") or []:
        oac = row.get("opening_anchor_contract") or {}
        uid = str(row.get("unit_id"))
        if str(oac.get("source") or "") != "CONTINUITY_DERIVED_KEYFRAME" or not first.get(uid):
            continue
        # Roger 2026-09-27 (E09 option 1): a cut to a DIFFERENT visible subject cannot start from the
        # previous tail (it would open on the wrong person); only same-cast continuations stay tail-derived.
        prev_last = last_of_previous.get(uid)
        if prev_last and cast.get(first[uid], frozenset()) != cast.get(prev_last, frozenset()):
            continue
        if camera_grammar and prev_last and _authored_cut(inputs.contract, prev_last, first[uid]):
            continue
        # CAMERA_GRAMMAR_V1 (2026-10-24): S6 rejected this unit's tail start frame (speaker missing / at the
        # edge / extra face) or a controlled redo switched it: the unit starts from its own keyframe.
        if camera_grammar and uid in own_start_frame_units(inputs):
            continue
        # PR #286 at plan time (device 0080 E05 VU-001, 2026-11-21): S6's free declared-cast check rejects a
        # predecessor tail that shows another character / lacks the on-screen speaker, and the unit then opens
        # on its OWN keyframe.  The check reads only the storyboard + grouping, so the keyframe is generated
        # here with the rest instead of being discovered at S6 (one image, after the predecessor's clip).
        if camera_grammar and tail_cast_rejected(inputs, plan, uid):
            continue
        # Line-owner decision (2026-10-29): an explicit, authority-stamped own-keyframe decision in the S6
        # wave state applies on every episode, policy or not (nalu_pipeline start-frame-decision).
        if uid in line_owner_start_frame_units(inputs):
            continue
        out.add(first[uid])
    return out


def own_start_opener_shot_ids(inputs: "Inputs", *, camera_grammar: bool | None = None) -> set[str]:
    """First shots of CONTINUITY_DERIVED_KEYFRAME units that open on their OWN keyframe instead of the previous
    tail: an S6 wave-state own-start decision, a line-owner decision, or (plan time) a declared-cast rejection."""
    if camera_grammar is None:
        try:
            from tools.camera_grammar_policy import active
            camera_grammar = active(inputs.contract, episode=inputs.episode)
        except ImportError:
            camera_grammar = False
    try:
        plan = load_json(inputs.grouping_plan_path)
        anchors = inputs.anchor_plan
    except Exception:  # noqa: BLE001
        return set()
    first = {str(u.get("unit_id")): str((u.get("editorial_shot_ids") or [""])[0]) for u in plan.get("units") or []}
    own = set(line_owner_start_frame_units(inputs))
    if camera_grammar:
        own |= own_start_frame_units(inputs)
    out = set()
    for row in anchors.get("units") or []:
        uid = str(row.get("unit_id"))
        if str((row.get("opening_anchor_contract") or {}).get("source") or "") != "CONTINUITY_DERIVED_KEYFRAME":
            continue
        if first.get(uid) and (uid in own or (camera_grammar and tail_cast_rejected(inputs, plan, uid))):
            out.add(first[uid])
    return out


def promote_own_start_openers(inputs: "Inputs", decisions: list[dict[str, Any]],
                              derived_openers: set[str]) -> list[dict[str, Any]]:
    """An own-start opener whose semantic-novelty decision was an exact-SHA reuse of a keyframe that is itself a
    D-68 tail-derived opener (or of nothing) would "reuse" another unit's real tail -- exactly the frame the
    rejection keeps out -- or a still that never exists, and S6 then blocked OWN_KEYFRAME_NOT_GENERATED with no
    task to generate (PR #286 follow-up, device 0080 E05 VU-001 2026-11-21).  Such a row gets its own image (one
    task); a reuse of a real generated keyframe stays a reuse (no extra credits).  Rows updated in place."""
    own = own_start_opener_shot_ids(inputs)
    changed = []
    for row in decisions:
        if str(row.get("shot_id")) not in own or row.get("decision") == "NEW_KEYFRAME":
            continue
        if row.get("reuse_mode") != "EXACT_SHA_REUSE_OF_EARLIER_KEYFRAME":
            continue
        source = str(row.get("reuse_source") or "")
        if source and source not in derived_openers:
            continue
        row.update({"decision": "NEW_KEYFRAME", "superseded_reuse_source": source or None, "reuse_mode": None,
                    "reuse_source": None, "reuse_materialization": None, "novelty_classes": [],
                    "policy_basis": "OWN_START_FRAME_AFTER_TAIL_REJECTION: the reuse source is a tail-derived "
                                    "opener (or absent), so the own start frame needs its own image"})
        changed.append(row)
    return changed


def tail_cast_rejected(inputs: "Inputs", plan: dict[str, Any], unit_id: str) -> bool:
    """True when the shared declared-cast check (tail_cast_check, the one S6 runs) rejects the previous unit's
    tail as ``unit_id``'s start frame.  A check that cannot run never rejects (the unit stays tail-derived)."""
    try:
        import tail_cast_check as _tcc  # noqa: PLC0415
        prev = _tcc.previous_unit_ids(plan).get(str(unit_id))
        if not prev:
            return False
        return _tcc.tail_cast_mismatch(inputs.seedance, plan, str(unit_id), prev).get("verdict") == "REJECT"
    except Exception:  # noqa: BLE001
        return False


def line_owner_start_frame_units(inputs: "Inputs") -> set[str]:
    """Units whose S6 wave-state start_frame_source row carries ``decided_by: LINE_OWNER``."""
    if getattr(inputs, "dir", None) is None:
        return set()
    path = Path(inputs.dir) / "reports" / f"{inputs.episode}_S6_WAVE_STATE.json"
    try:
        rows = (load_json(path).get("start_frame_source") or {}) if path.is_file() else {}
    except Exception:  # noqa: BLE001
        return set()
    return {str(uid) for uid, row in rows.items()
            if isinstance(row, dict) and row.get("start_frame_source") == "OWN_KEYFRAME_TAIL_REJECTED"
            and row.get("decided_by") == "LINE_OWNER"}


def own_start_frame_units(inputs: "Inputs") -> set[str]:
    """Units the S6 wave state records as start_frame_source OWN_KEYFRAME_TAIL_REJECTED."""
    if getattr(inputs, "dir", None) is None:
        return set()
    path = Path(inputs.dir) / "reports" / f"{inputs.episode}_S6_WAVE_STATE.json"
    try:
        rows = (load_json(path).get("start_frame_source") or {}) if path.is_file() else {}
    except Exception:  # noqa: BLE001
        return set()
    return {str(uid) for uid, row in rows.items()
            if isinstance(row, dict) and row.get("start_frame_source") == "OWN_KEYFRAME_TAIL_REJECTED"}


def park_obsolete_keyframe_prompts(prompt_dir: Path, keyframe_dir: Path, current: set[str]) -> list[str]:
    """OBSOLETE_KEYFRAME_PROMPT_V1 (焚骨宴 E12 S5, 2026-12-14): after #609 the lamplight shot E12-S04-04 was no longer a
    movement exchange and lost its own keyframe, but its old prompt (with the "moment before the strike" line) stayed
    in prompts/keyframes -- the batch review read it, and S5 would have bought an image for it (a prompt without a
    png counts as a missing keyframe).  A prompt this build did not write and whose image does not exist moves to
    ``_superseded/``.  A prompt whose image exists is history and stays.  Never raises."""
    moved: list[str] = []
    try:
        if not prompt_dir.is_dir():
            return moved
        for prompt in sorted(prompt_dir.glob("*-KEYFRAME-V*.txt")):
            key = prompt.stem
            if key in current:
                continue
            shot, _sep, version = key.rpartition("-KEYFRAME-V")
            if (keyframe_dir / f"{shot}-keyframe-v{version}.png").is_file():
                continue
            aside = prompt_dir / "_superseded"
            aside.mkdir(parents=True, exist_ok=True)
            target = aside / f"{prompt.stem}.{datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%SZ')}{prompt.suffix}"
            prompt.replace(target)
            moved.append(str(target))
    except Exception:  # noqa: BLE001 - a stale prompt is not worth a failed build
        return moved
    return moved


def compile_tasks(inputs: Inputs, rows: list[dict[str, Any]], prompt_dir: Path,
                  keyframe_dir: Path, gate_ref: str, model: str, resolution: str,
                  dropped: list[dict[str, str]], task_version: str = "V1",
                  workers: int | None = None) -> list[dict[str, Any]]:
    """Compile every shot's keyframe task concurrently, deterministically ordered.

    Non-paid preparation: each shot writes its own prompt file and reads only shared,
    immutable inputs, so the shots are independent.  The one cross-shot datum,
    ``dropped_prompt_segments``, is collected per shot and merged in input order after
    the pool drains — concurrent appends to one list would interleave and make the
    report nondeterministic.  Any shot's exception propagates and fails the whole
    build; a partially written prompt set is never reported as success.

    Reference-image SHA verification inside compile_task is file I/O and releases the
    GIL, which is where this actually wins; the prompt text building itself is cheap.
    """
    if not rows:
        return []
    from concurrent.futures import ThreadPoolExecutor  # noqa: PLC0415

    if workers is None:
        workers = min(8, len(rows))
    per_row_dropped: list[list[dict[str, str]]] = [[] for _ in rows]
    results: list[dict[str, Any] | None] = [None] * len(rows)

    def _one(index: int, row: dict[str, Any]) -> None:
        results[index] = compile_task(
            inputs, row, prompt_dir, keyframe_dir, gate_ref, model, resolution,
            per_row_dropped[index], task_version,
        )

    if workers <= 1:
        for index, row in enumerate(rows):
            _one(index, row)
    else:
        with ThreadPoolExecutor(max_workers=min(workers, len(rows))) as pool:
            futures = [pool.submit(_one, index, row) for index, row in enumerate(rows)]
            for future in futures:
                future.result()
    for segments in per_row_dropped:
        dropped.extend(segments)
    return [task for task in results if task is not None]


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Build the Giggle IMAGE manifest for one episode's per-shot keyframes.",
    )
    parser.add_argument("--episode", required=True, help="Episode id, e.g. E01")
    parser.add_argument("--preproduction-dir", required=True, type=Path)
    parser.add_argument("--contract", required=True, type=Path,
                        help="Episode generation contract JSON (visual_culture_contract authority)")
    parser.add_argument("--asset-library", required=True, type=Path,
                        help="ai_drama.production_asset_library.v1 JSON; PENDING entries are allowed")
    parser.add_argument("--out", required=True, type=Path, help="Manifest output path")
    parser.add_argument("--precheck-only", action="store_true",
                        help="Run submit_giggle_image_manifest.py --precheck-only after writing the manifest")
    parser.add_argument("--locations-only", "--subset-existing-bindings-only", dest="locations_only",
                        action="store_true",
                        help="Emit only tasks whose every binding already exists (environment-only shots)")
    parser.add_argument("--report", type=Path, default=None,
                        help="Build report path; defaults to <out stem>_report.json")
    parser.add_argument("--prompt-dir", type=Path, default=None,
                        help="Prompt output dir; defaults to <out parent>/prompts/keyframes")
    parser.add_argument("--keyframe-dir", type=Path, default=None,
                        help="Flat keyframe destination; defaults to <preproduction-dir>/keyframes")
    parser.add_argument("--awaited-asset-dir", type=Path, default=None,
                        help="Directory where stage 3(a) will write identity/prop/scene plates; "
                             "defaults to <asset-library parent>/asset_library")
    parser.add_argument("--engine-root", type=Path, default=DEFAULT_ENGINE_ROOT)
    parser.add_argument("--python", type=Path, default=Path(sys.executable))
    parser.add_argument("--model", default=ACTIVE_IMAGE_MODEL)
    parser.add_argument("--image-resolution", default=None, choices=["1K", "2K"],
                        help="default: the registry policy's active resolution (tools/image_model_policy.py; "
                             "Roger 2026-10-30 seq=56 = 1K)")
    parser.add_argument("--provider-reference-exclusions", type=Path, default=None,
                        help="nalu.provider_reference_exclusions.v1 declaration (normally "
                             "$NALU_RUNTIME_ROOT/preproduction/<EP>/provider_reference_exclusions.json); "
                             "absent file = nothing excluded")
    parser.add_argument("--task-version", default="V1",
                        help="Portable task/output version such as V1 or V2; use a new value after a rejected attempt")
    args = parser.parse_args(argv)
    if args.image_resolution is None:
        from tools.image_model_policy import active_image_resolution
        args.image_resolution = active_image_resolution()

    task_version = str(args.task_version).strip().upper()
    if not re.fullmatch(r"V[1-9][0-9]*", task_version):
        raise SystemExit("--task-version must match V1, V2, ...")

    episode = str(args.episode).strip().upper()
    engine_root = args.engine_root.resolve()
    out_path = args.out.resolve()
    report_path = (args.report or out_path.with_name(out_path.stem + "_report.json")).resolve()
    prompt_dir = (args.prompt_dir or out_path.parent / "prompts" / "keyframes").resolve()
    keyframe_dir = (args.keyframe_dir or args.preproduction_dir / "keyframes").resolve()

    inputs = Inputs(
        episode, args.preproduction_dir.resolve(), args.contract.resolve(),
        args.asset_library.resolve(), engine_root,
        args.awaited_asset_dir.resolve() if args.awaited_asset_dir else None,
    )
    gate_ref = inputs.scene_authority_gate_ref()
    inputs.camera_note_scope = camera_note_decision(episode, inputs.dir, keyframe_dir)
    try:
        inputs.provider_reference_exclusions = _pre.load_declaration(
            args.provider_reference_exclusions, episode=episode)
    except _pre.ExclusionError as exc:
        raise SystemExit(str(exc)) from None

    inputs.redo_revisions = load_redo_revisions(inputs.dir)
    decisions = decide_keyframes(inputs)
    # D-68 (Roger seq=36, 2026-09-18): a unit whose opening anchor is CONTINUITY_DERIVED_KEYFRAME starts
    # from the PREVIOUS unit's real final frame (materialised by the wave scheduler, reviewed by Q1 then),
    # so its opener is NOT generated here from text — E06's same-scene jump cuts came from exactly that
    # (text-generated openers that ignored the tail).  Secondary keyframes inside such units stay.
    derived_openers = derived_opener_shot_ids(inputs)
    deferred = [row for row in decisions if row["decision"] == "NEW_KEYFRAME" and str(row.get("shot_id")) in derived_openers]
    for row in deferred:
        row["decision"] = "DEFERRED_TO_PREVIOUS_UNIT_REAL_FINAL_FRAME"
        row["decision_basis"] = "D-68 continuity-derived opener: start frame = previous unit real tail"
    # an own-start opener (tail rejected) must not "reuse" a tail copy: promote it to its own image
    promote_own_start_openers(inputs, decisions, derived_openers)
    # CAMERA_GRAMMAR_V1 monologue groups (owner 2026-11-01): the continuation of a speaker's take after a cutaway
    # reuses that take's keyframe (same setup, no new image)
    monologue_keyframe_reuse(inputs, decisions)
    new_shots = [row for row in decisions if row["decision"] == "NEW_KEYFRAME"]
    reuse_shots = [row for row in decisions if row["decision"] != "NEW_KEYFRAME"]

    dropped_prompt_segments: list[dict[str, str]] = []
    try:
        all_tasks = compile_tasks(inputs, new_shots, prompt_dir, keyframe_dir, gate_ref,
                                  args.model, args.image_resolution, dropped_prompt_segments,
                                  task_version)
    except _pre.ExclusionError as exc:
        raise SystemExit(str(exc)) from None
    if not args.locations_only:
        park_obsolete_keyframe_prompts(prompt_dir, keyframe_dir, {str(t.get("task_key")) for t in all_tasks})
    selected = [task for task in all_tasks if task_is_fully_bound(task)] if args.locations_only else all_tasks
    if not selected:
        raise SystemExit("no tasks selected; nothing to write")

    manifest = build_manifest(inputs, selected, keyframe_dir, args.model,
                              args.image_resolution, args.locations_only)
    atomic_json(out_path, manifest)

    awaited: dict[str, list[str]] = {}
    deferred: dict[str, list[str]] = {}
    for task in all_tasks:
        rows = task.get("pending_bindings") or []
        if rows:
            awaited[str(task["task_key"])] = sorted({str(row["awaited_path"]) for row in rows})
        upgrades = task.get("deferred_binding_upgrades") or []
        if upgrades:
            deferred[str(task["task_key"])] = sorted({str(row["awaited_path"]) for row in upgrades})

    report: dict[str, Any] = {
        "schema": SCHEMA_REPORT,
        "episode": episode,
        "generated_at": utc_now(),
        "manifest": str(out_path),
        "manifest_sha256": sha256_file(out_path),
        "prompt_dir": str(prompt_dir),
        "keyframe_dir": str(keyframe_dir),
        "keyframe_naming_contract": "{shot_id}-keyframe-v{N}.png (flat dir)",
        "keyframe_camera_note_scope": inputs.camera_note_scope,
        "inputs": {
            "generation_contract": str(inputs.contract_path),
            "generation_contract_sha256": inputs.contract_sha256,
            "subspace_shot_plan": str(inputs.subspace_plan_path),
            "episode_global_space_map_authority": str(inputs.authority_path),
            "editorial_seedance_manifest": str(inputs.seedance_path),
            "video_unit_anchor_plan": str(inputs.anchor_plan_path),
            "video_unit_grouping_plan": str(inputs.grouping_plan_path),
            "asset_library": str(inputs.asset_library_path),
            "awaited_asset_dir": str(inputs.awaited_asset_dir),
            "asset_library_schema": inputs.asset_library.get("schema"),
        },
        "keyframe_policy": {
            "mode": "SEMANTIC_NOVELTY_ONLY_WITH_CROSS_EPISODE_REUSE",
            "one_keyframe_per_editorial_shot_forbidden": True,
            "generate_new_only_for": list(NOVELTY_CLASSES),
            "cross_episode_reuse": (
                "NONE_AVAILABLE: this is the first episode, so no earlier episode has admitted keyframes"
                if episode_ordinal(episode) == 1
                else "CHECK_EARLIER_EPISODE_KEYFRAME_LIBRARY_FOR_EXACT_SHA_REUSE_BEFORE_PAID_SUBMIT"
            ),
            "non_interpolable_dimension_rule": sorted(NON_INTERPOLABLE_DIMENSIONS),
        },
        "decision_summary": {
            "editorial_shot_count": len(decisions),
            "new_keyframes": len(new_shots),
            "reuse_no_new_keyframe": len(reuse_shots),
            "reuse_modes": {
                mode: sum(1 for row in reuse_shots if row.get("reuse_mode") == mode)
                for mode in sorted({str(row.get("reuse_mode")) for row in reuse_shots})
            },
            "novelty_class_counts": {
                name: sum(1 for row in new_shots if name in (row.get("novelty_classes") or []))
                for name in NOVELTY_CLASSES
            },
            "one_keyframe_per_editorial_shot": len(new_shots) == len(decisions),
        },
        "decision_table": decisions,
        "tasks_emitted": [task["task_key"] for task in selected],
        # READABLE_FACE_PRECHECK_V1: rewritten / advisory face-hiding wording (never blocks)
        "readable_face_precheck": [f"{row['advisory']}:{row['action']}" for task in selected
                                   for row in task.get("readable_face_precheck") or []],
        "tasks_withheld_from_this_manifest": [
            task["task_key"] for task in all_tasks if task not in selected
        ],
        "awaited_identity_files_by_task": awaited,
        "awaited_identity_files_unique": sorted({p for rows in awaited.values() for p in rows}),
        "deferred_scene_plate_upgrades_by_task": deferred,
        "deferred_scene_plate_upgrades_unique": sorted({p for rows in deferred.values() for p in rows}),
        "deferred_scene_plate_note": (
            "These tasks currently satisfy the exactly-one-scene-reference rule with the shot's "
            "own rendered subspace topology plate (file exists, SHA verifies, QA PASS). They do "
            "not block precheck; rebuild after stage 3(a) to bind the real LOC plate."
        ),
        "scene_reference_policy": (
            "submit_giggle_image_manifest.validate_task requires exactly one scene/destination_scene "
            "binding. Until the stage-3(a) LOC plate is registered, the shot's own rendered subspace "
            "topology plate carries the role, labelled FALLBACK_LOCAL_TOPOLOGY_RENDER, matching the "
            "already-passing stage-3(a) location tasks."
        ),
        "dropped_prompt_segments": dropped_prompt_segments,
        "dropped_prompt_segments_note": (
            "Optional decorative lines whose authored source text carried an extend-word "
            "(持续/保持/连续) or a completion_state / primary_action substring are dropped from the still "
            "prompt rather than rewritten. "
            "Required authority lines are never dropped; they hard-fail the build instead."
        ),
        "credits": credit_estimate(engine_root, len(selected)),
    }
    report.update(provider_reference_exclusion_summary(inputs, selected))
    # CAMERA_GRAMMAR_V1: openers that now get their own keyframe instead of the previous tail
    cut_openers = sorted(derived_opener_shot_ids(inputs, camera_grammar=False) - derived_openers)
    if cut_openers:
        report["camera_grammar_cut_openers"] = cut_openers

    if args.precheck_only:
        batch_out = report_path.parent / f"{out_path.stem}_precheck.json"
        report["precheck_batch"] = run_precheck(
            args.python.resolve(), engine_root, out_path, batch_out,
        )
        report["precheck_per_task"] = precheck_each_task(
            args.python.resolve(), engine_root, out_path,
            report_path.parent / f"{out_path.stem}_precheck_per_task", selected,
        )
        rows = report["precheck_per_task"]
        report["precheck_summary"] = {
            "tasks_checked": len(rows),
            "pass": sorted(row["task_key"] for row in rows if row["status"] == "PASS"),
            "fail": [
                {"task_key": row["task_key"], "error": row["error"],
                 "pending_bindings": row["pending_bindings"]}
                for row in rows if row["status"] == "FAIL"
            ],
            "pass_count": sum(1 for row in rows if row["status"] == "PASS"),
            "fail_count": sum(1 for row in rows if row["status"] == "FAIL"),
        }

    atomic_json(report_path, report)
    print(json.dumps({
        "manifest": str(out_path),
        "report": str(report_path),
        "editorial_shots": len(decisions),
        "new_keyframes": len(new_shots),
        "reuse": len(reuse_shots),
        "tasks_emitted": len(selected),
        "precheck": (report.get("precheck_summary") or {}).get("pass_count")
        if args.precheck_only else None,
        "planned_credits": report["credits"]["planned_credits"],
    }, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
