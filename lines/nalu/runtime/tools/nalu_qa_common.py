#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""nalu_qa_common.py — shared primitives for the nalu QA route (D-1…D-9).

Everything in this module is deterministic and side-effect free apart from the
atomic writers.  It holds:

  * fixed geography (engine clone, runtime, venv) — identical to nalu_pipeline.py;
  * the reviewer identity constant that every machine-review record must carry;
  * sha256 / atomic-write / utc helpers that match the engine's own conventions;
  * ``engine_module()`` so the QA tools call the ENGINE's own gate code instead
    of re-implementing a check (the whole design contract of this line);
  * ``Expectations`` — the authoritative per-episode expectation extractor.  A
    review request must show the reviewer what the SCRIPT says, never what the
    image says, so every expectation here is read out of the authored layers
    (generation contract → editorial seedance manifest → anchor plan →
    start-frame contracts → asset library / wardrobe bible).
"""

from __future__ import annotations
import sys as _sys, pathlib as _pathlib
_sys.path.insert(0, str(_pathlib.Path(__file__).resolve().parents[0]))  # nalu_paths lives in tools/
import nalu_paths as _np  # portable ENGINE_ROOT / RUNTIME_ROOT / VENV_PYTHON (env or auto-detect)
import nalu_series_scope as _series_scope
import nalu_media_tools as _media
import contract_shapes as _shapes

import hashlib
import importlib
import json
import os
import re
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

# --------------------------------------------------------------------------- #
# fixed geography (must stay identical to nalu_pipeline.py)
# --------------------------------------------------------------------------- #
ENGINE = Path(f"{_np.ENGINE_ROOT}")
RUNTIME = Path(f"{_np.RUNTIME_ROOT}")
VENV = Path(f"{_np.VENV_PYTHON}")
RT = RUNTIME / "runtime"
RT_TOOLS = Path(f"{_np.TOOLS_DIR}")  # port fix 2026-09-15
RT_CONFIGS = RT / "configs"
REVIEWS_ROOT = RT / "reviews"
STATE_DIR = RT / "pipeline_state"
ASSET_LIBRARY = RT / "asset_library.json"
CHARACTER_REGISTRY = Path(
    os.environ.get("QINGSHAN_CHARACTER_REGISTRY")
    or ((RT / "character_asset_registry.json")
        if (RT / "character_asset_registry.json").is_file()
        else (RT / "nalu_character_asset_registry.json"))
).expanduser().resolve()
CHARACTER_SOURCES = RT / "character_sources"
GATE_REGISTRY = ENGINE / "configs/GATE_REGISTRY_v3_20260716.json"
REROLL_POLICY = ENGINE / "configs/reroll_cost_guard_policy_v1_20260716.json"
DIALOGUE_QA_POLICY = RT_CONFIGS / "BASIC_DIALOGUE_QA_POLICY.json"
NALU_WORK = Path(os.environ.get("NALU_WORK_ROOT") or (ENGINE / "workflow/nalu")).expanduser().resolve()
SCRIPTS = ENGINE / "workflow/claude_writer_agent/scripts"

#: OTS_LISTENER_V1 (line owner 2026-11-23): a dialogue unit may show the non-speaking listener as an
#: over-the-shoulder foreground figure -- back of the head and one shoulder, face never shown.  The writer
#: declares it with face_visibility BACK_OF_HEAD_ONLY / BACK_OF_HEAD_OTS / OTS_LISTENER / BACK_AND_SHOULDERS_ONLY.
OTS_FACE_HIDDEN = re.compile(r"(?:^|_)(?:OTS|BACK_OF_(?:THE_)?HEAD)(?:_|$)"
                             r"|^BACK_AND_SHOULDERS?_ONLY$|^SHOULDERS?_AND_BACK_ONLY$")



def _modern_world(vcc: dict[str, Any]) -> bool:
    """The writer's visual-culture contract names a modern world (现代 / 当代 / urban / contemporary ...) and no
    pre-modern one (tools/visual_culture_contract.is_premodern_period word lists)."""
    try:
        vc = engine_module("visual_culture_contract")
        text = " ".join(str(vcc.get(k) or "") for k in ("story_world", "production_design", "profile_id"))
        text = vc._NEGATED_MODERN.sub(" ", text.replace("_", " ").replace("-", " "))
        return bool(vc._MODERN_WORDS.search(text)) and not vc.is_premodern_period(vcc)
    except Exception:  # noqa: BLE001 -- unknown: keep the engine set
        return False


def contemporary_world(contract: dict[str, Any] | None) -> bool:
    """ERA_SCOPED_PERIOD_LOCK_V1 (El hombre de España E01, 2026-12-15: modern Barcelona failed the period lock): the
    series is set today -- a contemporary era_lock (CONTEMPORARY / MODERN / PRESENT_DAY / MODERN_URBAN) or a modern
    world in the writer's own words -- and not pre-modern.  Anachronism rules (the Song-China forbidden set, in-world
    Latin signage counted as an anachronism) never apply to it; burned captions still do."""
    vcc = (contract or {}).get("visual_culture_contract") if isinstance(contract, dict) else None
    if not isinstance(vcc, dict):
        return False
    try:
        vc = engine_module("visual_culture_contract")
        if vc.is_premodern_period(vcc, dialogue_language=contract.get("dialogue_language")):
            return False
        return bool(vc.is_contemporary_era(vcc)) or _modern_world(vcc)
    except Exception:  # noqa: BLE001 -- unknown: keep the period checks
        return False


def ots_face_hidden(face_visibility: Any) -> bool:
    """True for a declared over-the-shoulder / back-of-head figure (present in frame, face not shown)."""
    return bool(OTS_FACE_HIDDEN.search(str(face_visibility or "").strip().upper()))


def ots_expectation(cast: list[dict[str, Any]]) -> dict[str, Any]:
    """The reviewer-facing note for declared OTS figures (empty when none, so other items are unchanged)."""
    names = sorted({str(row.get("character")) for row in cast or []
                    if row.get("character") and ots_face_hidden(row.get("face_visibility"))})
    if not names:
        return {}
    return {"over_the_shoulder_characters": names,
            "over_the_shoulder_note": ("Each name in over_the_shoulder_characters is present as a foreground figure "
                                       "seen from behind (back of the head and one shoulder) with the face never shown; "
                                       "that figure counts as the declared character, not an invented or extra person, "
                                       "and only the other declared faces are visible.")}


def require_ffmpeg() -> str:
    """Resolve the deployment's ffmpeg only when a media route needs it."""
    return _media.require_ffmpeg()


def require_ffprobe() -> str:
    """Resolve the deployment's ffprobe only when a media route needs it."""
    return _media.require_ffprobe()

# The start-frame receipt path convention is fixed by
# build_nalu_preproduction.py:1006-1007 (``expected_evidence_ref``) and resolved
# against the ENGINE root by grouped_anchor_semantic_contract._resolve, which
# compile_grouped_seedance_manifest.py:858 calls with root=ROOT.
START_FRAME_EVIDENCE_RELDIR = "reports/start_frame_evidence"

# --------------------------------------------------------------------------- #
# the reviewer identity — no record may claim a review it did not receive
# --------------------------------------------------------------------------- #
def review_identity(environ: dict[str, str]) -> tuple[str, str]:
    """Allow an explicit reviewer without silently inheriting another model's name.

    Both fields travel together through request, validation and materialisers.
    Existing deployments with neither override retain their configured legacy
    reviewer; specifying only one field is an error, never an inferred review.
    """
    keys = ("NALU_QA_REVIEWER_ID", "NALU_QA_REVIEW_METHOD")
    if not any(key in environ for key in keys):
        return "claude-code-nalu-vlm", "CLAUDE_VLM_STRUCTURED_REVIEW"
    values = tuple(str(environ.get(key) or "").strip() for key in keys)
    if not all(values):
        raise ValueError("QA_REVIEWER_ID_AND_METHOD_REQUIRED_TOGETHER")
    return values


REVIEWER_ID, REVIEW_METHOD = review_identity(os.environ)
#: reviewer_type accepted by shot_media_admission_gate.py:607 for a P0 gate.
REVIEWER_TYPE = "AI_VISUAL"
MIN_OBSERVATION_CHARS = 20

SCHEMA_REQUEST = "nalu.vlm_review_request.v1"
SCHEMA_ANSWERS = "nalu.vlm_review_answers.v1"
SCHEMA_SUBMITTED = "nalu.vlm_review_submitted.v1"

TEMPLATE_MARKER = "__NOT_A_REVIEW_FILL_EVERY_NULL__"

#: ``video_q2`` is the Q2 VIDEO_ASSEMBLY content review (D-7).  It is a
#: separate kind from ``post_gen_plot`` on purpose: post_gen_plot asks only the
#: five basic-plot questions post_generation_qa_scope_gate.py ALLOWS, while
#: shot_media_admission_gate.py in VIDEO_ASSEMBLY mode additionally needs a
#: VLM_STRUCTURED_STATE_QA_V1 block and a closed-set anachronism answer.  Every
#: video_q2 question is inside the allowed scope — none of the sixteen
#: FORBIDDEN_POST_GENERATION_CHECKS (gesture / microexpression / choreography /
#: trajectory / optical-flow / motion-energy families) is asked.
#: ``action_role`` is the exact-output action-role verification of a unit's
#: START frame that shot_media_admission_gate.precheck_submission_inputs demands
#: (``_requires_exact_action_role_evidence``: interaction_topology_contract.required)
#: before any paid VIDEO submit: who initiates, who receives, who owns each prop.
#: ``script_review`` is the SCRIPT-STAGE independent read (line owner 2026-11-01):
#: before the script is locked and before any paid prep, a reviewer that did not
#: write it reads an anonymised synopsis and answers a closed questionnaire from
#: the text alone.  It is a kind of THIS protocol so it is bound, validated and
#: audited exactly like every other nalu review — but its item verdict is never
#: PASS: a script review raises confusion points the writer must answer, and it is
#: non-blocking unless the line owner turns the switch on.  See script_review.py.
KINDS = ("identity", "keyframe", "start_frame", "post_gen_plot", "video_q2", "action_role",
         "script_review")
#: kinds whose item verdict can admit an asset.  script_review is deliberately not
#: one: nothing about a synopsis is admitted or rejected.
MEDIA_KINDS = ("identity", "keyframe", "start_frame", "post_gen_plot", "video_q2", "action_role")
#: engine-root receipt dir for qingshan.exact_output_action_role_verification.v1
ACTION_ROLE_EVIDENCE_RELDIR = "reports/action_role_evidence"


# --------------------------------------------------------------------------- #
# primitives
# --------------------------------------------------------------------------- #
def now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def run_id() -> str:
    return datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")


def sha256_file(path: Path | str) -> str | None:
    path = Path(path)
    if not path.is_file():
        return None
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def sha256_text(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def canonical_sha256(value: Any) -> str:
    return sha256_text(json.dumps(value, ensure_ascii=False, sort_keys=True,
                                  separators=(",", ":")))


def characters_in_episode_shots(contract: Any) -> set[str] | None:
    """Character ids that appear in at least one shot of a generation contract (cast, any field naming the id,
    or a dialogue line prefixed with the character's name).  None when the contract has no readable shots: the
    caller then treats every character as present (fail closed).  焚骨宴 E06 (box .11, 2026-12-07): 秋雁 / 晚翠
    had identity cards and character entities but no shot, and their honest review REJECT stopped S3."""
    if not isinstance(contract, dict):
        return None
    shots = contract.get("shots")
    if not isinstance(shots, list) or not shots:
        return None
    entities = [e for e in contract.get("character_entities") or [] if isinstance(e, dict)
                and e.get("character_id")]
    ids = {str(e["character_id"]) for e in entities}
    strings: set[str] = set()

    def walk(node: Any) -> None:
        if isinstance(node, dict):
            for value in node.values():
                walk(value)
        elif isinstance(node, list):
            for value in node:
                walk(value)
        elif isinstance(node, str):
            strings.add(node.strip())

    walk(shots)
    present = {cid for cid in ids if cid in strings}
    for entity in entities:
        name = str(entity.get("canonical_name") or entity.get("name") or "").strip()
        if name and any(s.startswith((f"{name}：", f"{name}:")) for s in strings):
            present.add(str(entity["character_id"]))
    return present


def read_json(path: Path | str, default: Any = None) -> Any:
    path = Path(path)
    if not path.is_file():
        return default
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return default


def write_json(path: Path | str, payload: Any) -> Path:
    """Atomic write — temp file then os.replace, the engine's own convention."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_suffix(path.suffix + ".part")
    temp.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n",
                    encoding="utf-8")
    os.replace(temp, path)
    return path


def portable(path: Path | str, root: Path = ENGINE) -> str:
    """Engine-root-relative when possible — what the engine gates expect."""
    path = Path(path)
    try:
        return str(path.relative_to(root))
    except ValueError:
        return str(path)


def engine_module(name: str):
    """Import an ENGINE tool module so its own logic is used, never a copy."""
    for entry in (str(ENGINE), str(ENGINE / "tools")):
        if entry not in sys.path:
            sys.path.insert(0, entry)
    return importlib.import_module(name)


def gate_parameters(gate_id: str) -> dict[str, Any]:
    registry = read_json(GATE_REGISTRY, {}) or {}
    for row in registry.get("gates") or []:
        if row.get("gate_id") == gate_id:
            return row.get("parameters") or {}
    return {}


# --------------------------------------------------------------------------- #
# per-episode paths (the subset the QA route needs; mirrors nalu_pipeline.Paths)
# --------------------------------------------------------------------------- #

#: Opening-anchor sources whose start frame is the previous unit's real tail (no own S5 keyframe task):
#: CONTINUITY_DERIVED_KEYFRAME (anchor policy v4) and PREVIOUS_UNIT_REAL_FINAL_FRAME (hard continuation).
#: Until such a unit's image exists it is not a Q1 / start-frame item (reviewed with the S6 video).
TAIL_SOURCED_OPENINGS = frozenset({"CONTINUITY_DERIVED_KEYFRAME", "PREVIOUS_UNIT_REAL_FINAL_FRAME"})


class QaPaths:
    def __init__(self, episode: str) -> None:
        self.episode = episode
        # Episode names are not globally unique (a new production also starts at
        # E01).  Every reusable authority therefore comes from the selected
        # series scope, never from the historical NALU-YEWUJIANG constants above.
        self.scope = _series_scope.resolve_scope(episode)
        self.scope_id = str(self.scope["scope_id"])
        self.series_id = str(self.scope["series_id"])
        self.asset_library = Path(self.scope["asset_library"])
        self.asset_library_seed = Path(self.scope["asset_library_seed"])
        self.character_registry = Path(self.scope["character_registry"])
        self.character_sources = Path(self.scope["character_sources"])
        self.entity_registry = Path(self.scope["entity_registry"])
        self.voice_registry = Path(self.scope["voice_registry"])
        self.voice_cast = Path(self.scope["voice_cast"])
        self.lexicon = Path(self.scope["lexicon"])
        prefix = f"{episode}_"
        self.work = NALU_WORK / episode
        self.preprod = self.work / "preproduction"
        self.preprod_reports = self.preprod / "reports"
        self.keyframes = self.preprod / "keyframes"
        self.identity = self.work / "identity"
        self.plates = self.identity / "plates"
        self.video_media = self.work / "video"
        self.assembly = self.work / "assembly"
        state = read_json(STATE_DIR / f"{episode}.json", {}) or {}
        remembered = (state.get("layers") or {}).get("paths") or {}
        state_scope = ((state.get("series_scope") or {}).get("scope_id")
                       or state.get("series_scope_id"))
        if remembered and state_scope not in (None, self.scope_id):
            raise SystemExit(
                f"PIPELINE_STATE_SCOPE_MISMATCH:{state_scope}!={self.scope_id}"
            )
        self.narrative = Path(
            remembered.get("narrative_canonical")
            or SCRIPTS / f"{episode}_NARRATIVE_CANONICAL_v1.md"
        )
        self.directing = Path(
            remembered.get("directing_script")
            or SCRIPTS / f"{episode}_DIRECTING_SCRIPT_v1.md"
        )
        self.contract = Path(
            remembered.get("generation_contract")
            or SCRIPTS / f"{episode}_GENERATION_CONTRACT_v1.json"
        )
        self.writer_manifest = Path(
            remembered.get("writer_manifest")
            or SCRIPTS / f"{episode}_manifest_v1.json"
        )
        # Optional repair QA context: never replace the active episode state or
        # write new-image receipts into the previous production's QA directory.
        context_path = os.environ.get("NALU_QA_CONTEXT")
        context = None
        if context_path:
            context = read_json(Path(context_path), {}) or {}
            if (context.get("episode") != episode
                    or context.get("scope_id") != self.scope_id):
                raise SystemExit("QA_CONTEXT_SCOPE_MISMATCH")
            selected = {}
            for name in ("preproduction", "contract", "identity_library"):
                row = context.get(name) or {}
                path = Path(str(row.get("path") or "")).resolve()
                if not path.is_relative_to(self.work.resolve()):
                    raise SystemExit(f"QA_CONTEXT_OUTSIDE_EPISODE:{name}")
                if name == "preproduction":
                    if not path.is_dir():
                        raise SystemExit("QA_CONTEXT_PREPRODUCTION_MISSING")
                elif not path.is_file() or sha256_file(path) != row.get("sha256"):
                    raise SystemExit(f"QA_CONTEXT_SHA_MISMATCH:{name}")
                selected[name] = path
            self.preprod = selected["preproduction"]
            self.preprod_reports = self.preprod / "reports"
            self.keyframes = self.preprod / "keyframes"
            self.contract = selected["contract"]
        self.editorial = self.preprod / f"{prefix}EDITORIAL_SEEDANCE_MANIFEST_V1.json"
        self.grouping_plan = self.preprod / f"{prefix}VIDEO_UNIT_GROUPING_PLAN_V1.json"
        self.anchor_plan = self.preprod / f"{prefix}VIDEO_UNIT_ANCHOR_PLAN_V1.json"
        self.start_frames = self.preprod / f"{prefix}START_FRAME_SEMANTIC_CONTRACTS_V1.json"
        #: the two authoring manifests that declare WHICH reference images a paid
        #: task will carry.  A review request names them (role + version + sha) so
        #: the reviewer sees the references the provider will actually be given;
        #: line owner 2026-11-01 item 4.  Same paths as nalu_pipeline.Paths.
        self.keyframe_manifest = self.preprod / f"{prefix}KEYFRAME_IMAGE_MANIFEST_V1.json"
        self.grouped_seedance = self.preprod / f"{prefix}GROUPED_SEEDANCE_MANIFEST_V1.json"
        # A repaired anchor selection and its semantic contracts form one
        # snapshot. Never mix a newly reviewed still with default old contracts.
        if context is not None:
            names = ("anchor_plan", "start_frames")
            present = [name in context for name in names]
            if any(present) and not all(present):
                raise SystemExit("QA_CONTEXT_ANCHORS_REQUIRED_TOGETHER")
            for name in names if all(present) else ():
                row = context[name]
                if not isinstance(row, dict) or not row.get("path"):
                    raise SystemExit(f"QA_CONTEXT_INVALID_REFERENCE:{name}")
                path = Path(row["path"]).resolve()
                if not path.is_relative_to(self.work.resolve()):
                    raise SystemExit(f"QA_CONTEXT_OUTSIDE_EPISODE:{name}")
                if not path.is_file() or sha256_file(path) != row.get("sha256"):
                    raise SystemExit(f"QA_CONTEXT_SHA_MISMATCH:{name}")
                setattr(self, name, path)
        self.identity_library = self.identity / "asset_library.json"
        self.reviewed_identity_regions = None
        if context is not None:
            self.identity_library = selected["identity_library"]
            if "reviewed_identity_regions" in context:
                row = context["reviewed_identity_regions"]
                path = Path(str(row.get("path") or "")).resolve()
                if not path.is_relative_to(self.work.resolve()):
                    raise SystemExit("QA_CONTEXT_OUTSIDE_EPISODE:reviewed_identity_regions")
                if not path.is_file() or sha256_file(path) != row.get("sha256"):
                    raise SystemExit("QA_CONTEXT_SHA_MISMATCH:reviewed_identity_regions")
                self.reviewed_identity_regions = path
        self.asset_requirements = RUNTIME / "preproduction" / episode / "asset_requirements.json"
        # QA outputs
        self.reviews = REVIEWS_ROOT / episode
        if context is not None:
            self.reviews = self.preprod_reports / "reviews"
        self.qa_root = self.preprod_reports / "qa"
        self.q1_dir = self.qa_root / "q1"
        #: Q2 VIDEO_ASSEMBLY admission (D-7) — one directory per video unit, with
        #: its extracted original-resolution frames, its five evidence files, its
        #: admission_request.json and the gate's own admission_result.json.
        self.q2_dir = self.qa_root / "q2"
        self.identity_qa = self.identity / f"{prefix}IDENTITY_QA_LOCK.json"
        self.identity_embed_cache = self.qa_root / "identity_face_crops"
        self.postgen_dir = self.qa_root / "post_generation"
        self.final_qa_dir = self.assembly / "final_qa"
        self.evidence_bundle = self.assembly / f"{prefix}MANDATORY_GATE_EVIDENCE.json"
        self.reroll_requests = self.qa_root / f"{prefix}REROLL_REQUESTS.json"
        self.reroll_ledger = self.qa_root / f"{prefix}REROLL_LEDGER.json"
        # engine-root canonical start-frame receipt dir (see the constant above)
        self.start_frame_evidence = ENGINE / START_FRAME_EVIDENCE_RELDIR
        self.start_frame_evidence_mirror = self.preprod_reports / "start_frame_evidence"
        if context is not None:
            self.start_frame_evidence = self.start_frame_evidence_mirror

    def keyframe(self, shot_id: str) -> Path:
        candidates = list(self.keyframes.glob(f"{shot_id}-keyframe-v*.png"))
        if not candidates:
            return self.keyframes / f"{shot_id}-keyframe-v1.png"

        def version(path: Path) -> tuple[int, str]:
            match = re.search(r"-keyframe-v(\d+)\.png$", path.name, re.I)
            return (int(match.group(1)) if match else 0, path.name)

        return max(candidates, key=version)

    def reusable_asset_library(self) -> Path:
        """Return this series' materialised library, or its declared seed.

        A foreign scope is required by ``nalu_series_scope`` to declare both
        paths.  Deliberately do not fall back to the default series when either
        is absent: an empty/new production must fail closed instead of reusing
        a same-named E01 from another show.
        """
        return self.asset_library if self.asset_library.is_file() else self.asset_library_seed


SOURCE_IMAGE_SUFFIXES = (".png", ".jpg", ".jpeg", ".webp")

#: Reference roles a reviewer must be able to see and label (line owner 2026-11-01
#: item 4).  Every authored role folds onto one of these; a generated frame is a
#: TARGET, not a reference, and is never listed as one.
REVIEW_REFERENCE_ROLES = ("IDENTITY", "WARDROBE", "SPACE", "PROP")
GENERATED_TARGET = "GENERATED_TARGET"
OTHER_REFERENCE_ROLE = "OTHER"
_NO_REFERENCE = object()


def _role_table() -> dict[str, str]:
    """Exact authored-role -> review-role labels; the long tail folds by needle."""
    return {
        "character": "IDENTITY", "character_reference": "IDENTITY",
        "character_identity_reference": "IDENTITY", "identity": "IDENTITY",
        "identity_plate": "IDENTITY", "identity_reference": "IDENTITY",
        "face_reference": "IDENTITY", "operator_source_reference": "IDENTITY",
        "own_base_plate_same_identity": "IDENTITY",
        "own_locked_plates_same_identity": "IDENTITY",
        "h3_face_and_body_reference_not_identity_authority": "IDENTITY",
        "character_wardrobe": "WARDROBE", "wardrobe": "WARDROBE",
        "wardrobe_plate": "WARDROBE", "wardrobe_state": "WARDROBE",
        "wardrobe_state_on_identity_plate": "WARDROBE",
        "episode_global_space_map": "SPACE", "global_space_map": "SPACE",
        "subspace_layout": "SPACE", "space": "SPACE", "space_map": "SPACE",
        "scene": "SPACE", "place": "SPACE", "environment": "SPACE",
        "prop": "PROP", "prop_reference": "PROP", "prop_identity": "PROP",
        "object_reference": "PROP",
        "keyframe": GENERATED_TARGET, "start_frame_keyframe": GENERATED_TARGET,
        "unit_video": GENERATED_TARGET, "original_resolution_frame": GENERATED_TARGET,
        "contact_sheet_2fps": GENERATED_TARGET,
        "admitted_new_event_entry_state": GENERATED_TARGET,
        "previous_tail_frame": GENERATED_TARGET,
        "derived_start_frame": GENERATED_TARGET,
    }


def review_role(raw: Any) -> str:
    """Fold any authored reference role onto IDENTITY / WARDROBE / SPACE / PROP."""
    token = re.sub(r"[^a-z0-9]+", "_", str(raw or "").strip().lower()).strip("_")
    if not token:
        return OTHER_REFERENCE_ROLE
    table = _role_table()
    if token in table:
        return table[token]
    for needle, role in (("wardrobe", "WARDROBE"), ("identity", "IDENTITY"),
                         ("character", "IDENTITY"), ("space", "SPACE"),
                         ("prop", "PROP"), ("scene", "SPACE")):
        if needle in token:
            return role
    return OTHER_REFERENCE_ROLE


def manifest_references(task: dict[str, Any]) -> list[dict[str, Any]]:
    """One manifest task's references in transmission order.

    ``reference_image_sequence`` is the authored order (richest: it carries the
    entity and the view); ``reference_images`` + ``reference_roles`` is the same
    array in older manifests.  Neither is re-sorted here: position is the
    provider's ``@Image1..N``, so position is what the reviewer is shown.
    """
    if not isinstance(task, dict):
        return []
    sequence = task.get("reference_image_sequence") or []
    if sequence:
        return [row for row in sequence if isinstance(row, dict)]
    paths = task.get("reference_images") or []
    roles = task.get("reference_roles") or []
    rows = []
    for index, value in enumerate(paths):
        role = roles[index] if index < len(roles) else None
        if isinstance(value, dict):
            rows.append(dict(value))
        else:
            rows.append({"path": str(value), "role": role})
    return rows


def _ordered_references(task: dict[str, Any]) -> list[dict[str, Any]]:
    return manifest_references(task)


def manifest_reference_index(manifest: Any, *, containers: tuple[str, ...] = ("tasks", "units")
                             ) -> dict[str, list[dict[str, Any]]]:
    """Every reference an authoring manifest declares, by every id a review may use.

    ``keyframe_json`` keys its tasks by ``task_key`` / ``shot_id`` /
    ``video_unit_id``; a grouped-video manifest keys its units by ``unit_id``.
    A review item is identified by whichever of those it carries, so the index
    answers all of them and no caller has to know which manifest it came from.
    """
    index: dict[str, list[dict[str, Any]]] = {}
    if not isinstance(manifest, dict):
        return index
    for container in containers:
        for row in manifest.get(container) or []:
            if not isinstance(row, dict):
                continue
            references = _ordered_references(row)
            if not references:
                continue
            for key in ("task_key", "shot_id", "video_unit_id", "unit_id"):
                value = str(row.get(key) or "")
                if value and value not in index:
                    index[value] = references
    return index


def manifest_references_for(index: dict[str, list[dict[str, Any]]], *ids: Any) -> list[dict[str, Any]] | None:
    """The first declared reference list for any of these ids, else None.

    None means "this manifest says nothing about this item" — different from an
    empty list, and never turned into an empty list by the caller.
    """
    for value in ids:
        key = str(value or "")
        if key and key in index:
            return index[key]
    return None


def find_scoped_operator_source(asset_id: str, folder: Path | str) -> Path | None:
    """Find one source image below a series-scoped private source root.

    StoryClaw stores new-series references in nested episode directories, for
    example ``character_sources/fobenshidao/E01``.  Matching stays anchored on
    the complete asset id so ``CHAR-LU`` cannot capture ``CHAR-LUWENHUI``.
    The priority order preserves the historical identity-lock behaviour.
    """
    root = Path(folder)
    if not root.is_dir():
        return None
    patterns = (
        f"{asset_id}.png",
        f"{asset_id}__SOURCE*",
        f"{asset_id}.*",
        f"{asset_id}__*",
        f"{asset_id}_*",
    )
    for pattern in patterns:
        candidates = sorted(
            (path for path in root.rglob(pattern)
             if path.is_file() and path.suffix.lower() in SOURCE_IMAGE_SUFFIXES
             # retired / held sources live in "_retired*" / "_hold*" folders and must never re-bind
             and not any(part.startswith("_") for part in path.relative_to(root).parts[:-1])),
            key=lambda path: str(path),
        )
        if candidates:
            return candidates[0]
    return None


# --------------------------------------------------------------------------- #
# authoritative expectations
# --------------------------------------------------------------------------- #
class Expectations:
    """Everything a reviewer is allowed to be told, read from authored layers.

    The reviewer never sees a "hint" derived from the image under review.  Every
    field here comes from the writer's four layers by way of the preproduction
    compiler, or from the asset library / wardrobe bible.
    """

    def __init__(self, episode: str) -> None:
        self.episode = episode
        self.p = QaPaths(episode)
        self.editorial = read_json(self.p.editorial, {}) or {}
        self.anchor_plan = read_json(self.p.anchor_plan, {}) or {}
        self.grouping = read_json(self.p.grouping_plan, {}) or {}
        self.start_frames = read_json(self.p.start_frames, {}) or {}
        episode_library = read_json(self.p.identity_library)
        if episode_library:
            project_id = str(episode_library.get("project_id") or "")
            if project_id != self.p.series_id:
                raise SystemExit(
                    f"EPISODE_ASSET_LIBRARY_PROJECT_MISMATCH:{self.p.identity_library}:"
                    f"{project_id}!={self.p.series_id}")
            self.library = episode_library
        else:
            self.library = read_json(self.p.reusable_asset_library(), {}) or {}
        if self.library:
            project_id = str(self.library.get("project_id") or "")
            if project_id != self.p.series_id:
                raise SystemExit(
                    f"SCOPED_ASSET_LIBRARY_PROJECT_MISMATCH:"
                    f"{self.p.reusable_asset_library()}:{project_id}!={self.p.series_id}")
        self.requirements = read_json(self.p.asset_requirements, {}) or {}
        # the generation contract (writer-agent scripts dir); D-35 creature/prop subjects are resolved from it
        # SCRIPT_GIVEN_CONTRACT_SHAPES_V1: a hand-written contract may carry props as {"reference_cards": [ids]}
        self.contract = _shapes.normalise(read_json(self.p.contract, {}) or {})
        self.shots = {str(row.get("shot_id")): row for row in self.editorial.get("shots") or []}
        # the entry_state each keyframe was BUILT for (build_keyframe_manifest.keyframe_entry_state): a movement
        # exchange's own keyframe is the moment before the move, so Q1 must not ask for the writer's mid-action
        # cut-in (Mac line L03 E02: Q1 rejected 「她刚站直」 on a frame built to show her crouched before the move)
        kf_manifest = read_json(self.p.keyframe_manifest, {}) or {}
        self.keyframe_entry = {str(t.get("shot_id")): str((t.get("source_shot_contract") or {}).get("entry_state") or "")
                               for t in kf_manifest.get("tasks") or [] if isinstance(t, dict) and t.get("shot_id")}
        # SCREENPLAY_V1 contracts without non_character_entities leave the editorial shot's props empty; the
        # contract shot's own props are the declared ones (Mac line L03 E02: Q1 called the scripted guns
        # UNDECLARED_STORY_PROP)
        self.contract_props = {str(s.get("shot_id")): list((s.get("prompt_spec") or {}).get("props") or [])
                               for s in (self.contract or {}).get("shots") or [] if isinstance(s, dict)}
        bible = self.editorial.get("wardrobe_bible") or {}
        self.wardrobe_by_id = {str(row.get("character_id")): row
                               for row in bible.get("characters") or []}
        self.wardrobe_by_name = {str(row.get("character")): row
                                 for row in bible.get("characters") or []}
        self.units = {str(row.get("unit_id")): row for row in self.anchor_plan.get("units") or []}
        self.grouping_units = {str(row.get("unit_id")): row
                               for row in self.grouping.get("units") or []}
        self.start_frame_units = {str(row.get("unit_id")): row
                                  for row in self.start_frames.get("units") or []}

    # ------------------------------------------------------------ vocabulary
    def character_ids(self) -> list[str]:
        return sorted(self.wardrobe_by_id)

    def room_props(self, spec: dict[str, Any], shot_id: str) -> dict[str, Any]:
        """Every prop the shot's start state puts in the room, by name; {} without a continuity ledger."""
        rows = (self.contract or {}).get("shots") or []
        own = next((s.get("prompt_spec") or {} for s in rows if isinstance(s, dict) and str(s.get("shot_id")) == shot_id), {})
        start = (((spec.get("continuity") or own.get("continuity") or {}).get("state") or {}).get("start") or {}).get("props") or {}
        names = {str(c.get("id")): str(c.get("name") or "") for c in
                 ((self.contract or {}).get("screenplay_v1") or {}).get("props") or [] if isinstance(c, dict)}
        found = sorted({names.get(str(pid)) or str(pid) for pid in start})
        return {"room_props": found} if found else {}

    def character_name_to_id(self) -> dict[str, str]:
        return {str(row.get("character")): str(row.get("character_id"))
                for row in self.wardrobe_by_id.values()}

    def forbidden_terms(self) -> list[str]:
        """The closed anachronism vocabulary actually enforced by the engine.

        Source of truth: anachronism_lock_gate.FORBIDDEN_VISIBLE_TERMS (the
        engine's own hardcoded closed set), unioned with this episode's authored
        negative_prompts so the review is contract-derived as the registry
        requires (``p0_questions_must_be_closed_and_contract_derived``).
        """
        terms: list[str] = []
        vcc = (self.contract or {}).get("visual_culture_contract")
        authored_world = isinstance(vcc, dict) and (
            str(vcc.get("era_lock") or "").strip().upper() == "AUTHORED_WORLD"
            or contemporary_world(self.contract) or _modern_world(vcc))
        # a CONTEMPORARY / modern world (Mac line L03 E02 「当代纽约地下世界」, era_lock CONTEMPORARY) is never held to the
        # Northern-Song period set either: Q1 failed Gunnar's leather-vest zipper as a forbidden modern element
        if authored_world:
            # an AUTHORED_WORLD contract carries its own world (modern city, Victorian London, ...): the engine's
            # period set (phones, cars, zippers ...) belongs to the qingshan Northern-Song profile and never applies,
            # exactly as for the prompt renderers.  Field device …1037 E01 (modern urban drama): the source's phone
            # call and car ride failed Q1 as "forbidden_visible_element:手机".  The contract's own
            # forbidden_influences replace it.
            terms.extend(str(value) for value in vcc.get("forbidden_influences") or [] if str(value).strip())
        else:
            try:
                gate = engine_module("anachronism_lock_gate")
                terms.extend(str(value) for value in getattr(gate, "FORBIDDEN_VISIBLE_TERMS", ()))
            except Exception:  # noqa: BLE001 — a missing engine module is reported, not fatal
                pass
        for shot in self.shots.values():
            for value in (shot.get("prompt_spec") or {}).get("negative_prompts") or []:
                if str(value) not in terms:
                    terms.append(str(value))
        return terms

    def contemporary_world(self) -> bool:
        """ERA_SCOPED_PERIOD_LOCK_V1: see :func:`contemporary_world`."""
        return contemporary_world(self.contract)

    # -------------------------------------------------------------- identity
    def identity_subjects(self, *, categories=("characters", "wardrobe", "props")) -> list[dict[str, Any]]:
        """One row per identity-plate subject, with its authored appearance."""
        rows: list[dict[str, Any]] = []
        assets = (self.library.get("assets") or {})
        for category in categories:
            for asset_id, asset in sorted((assets.get(category) or {}).items()):
                spec = asset.get("specification") or {}
                rows.append({
                    "item_id": asset_id,
                    "asset_id": asset_id,
                    "category": category,
                    "label": asset.get("label"),
                    "expectations": {
                        "asset_kind": spec.get("asset_kind"),
                        "canonical_name": spec.get("canonical_name") or asset.get("label"),
                        "aliases": spec.get("aliases") or [],
                        "appearance": spec.get("appearance_ch1") or spec.get("appearance")
                                      or spec.get("physical_function"),
                        "apparent_age_range": spec.get("apparent_age_range"),
                        "sex": spec.get("sex"),
                        "identity_lock_required_fields": spec.get("identity_lock_required_fields") or [],
                        "card_deliverables": spec.get("card_deliverables") or [],
                        "aspect_ratio": spec.get("aspect_ratio") or "9:16",
                        "wardrobe": self._wardrobe_expectation(asset_id, spec),
                        "visual_culture_palette": {
                            key: (spec.get("visual_culture") or {}).get(key)
                            for key in ("palette_base", "palette_accent", "palette_skin",
                                        "lighting_language", "image_texture")},
                        "forbidden_influences":
                            (spec.get("visual_culture") or {}).get("forbidden_influences") or [],
                    },
                })
        return rows

    def _wardrobe_expectation(self, asset_id: str, spec: dict[str, Any]) -> dict[str, Any]:
        override = (spec.get("wardrobe_state_overrides") or {}).get(asset_id)
        if override:
            # Match the image compiler: the authored per-shot state replaces,
            # rather than supplements, global clothing/condition descriptions.
            return {"character_id": asset_id,
                    "authored_description": str(override).strip(),
                    "source": "SHOT_WARDROBE_STATE_OVERRIDE"}
        row = self.wardrobe_by_id.get(asset_id)
        if row is None:
            owner = str(spec.get("owner_character_id") or "")
            row = self.wardrobe_by_id.get(owner)
        if row is None:
            return {}
        keys = ("character_id", "authored_description", "silhouette", "outer_layer", "inner_layer",
                "primary_color", "secondary_color", "material", "pattern", "belt_or_fastening",
                "footwear", "accessory", "condition", "continuity_key", "role_basis")
        # null = the authored wardrobe text does not decide this field; a reviewer
        # must not be asked to verify a value nobody authored.
        return {key: row.get(key) for key in keys if row.get(key) not in (None, "")}

    # -------------------------------------------------------------- keyframe
    def keyframe_items(self) -> list[dict[str, Any]]:
        """One row per planned keyframe (unit first shot), with its expectations."""
        rows: list[dict[str, Any]] = []
        # E02+ anchor policy v4: a unit whose opening anchor is CONTINUITY_DERIVED_KEYFRAME has no
        # keyframe task; its start frame is materialised at S6 from the previous unit's real tail
        # and reviewed then (same questionnaire).  Until that file exists it is not a Q1 item.
        derived: dict[str, dict[str, Any]] = {}
        try:
            anchors = json.loads(self.p.anchor_plan.read_text(encoding="utf-8")).get("units") or []
            for a in anchors:
                oac = a.get("opening_anchor_contract") or {}
                if str(oac.get("source") or "") in TAIL_SOURCED_OPENINGS:
                    derived[a["unit_id"]] = oac
        except Exception:  # noqa: BLE001
            derived = {}
        self.keyframe_items_skipped_continuity_derived = []
        # CAMERA_GRAMMAR_V1: the keyframe prompt's fixed-element requirement is scale-aware (close scales
        # need none, MEDIUM at most two); the reviewer judges space_anchors_match by the same rule.
        try:
            _cgp = engine_module("camera_grammar_policy")
            stamped = _cgp.active(self.contract, episode=self.episode)
        except Exception:  # noqa: BLE001
            _cgp, stamped = None, False
        for unit_id, unit in sorted(self.units.items()):
            shot_id = self._unit_first_shot_id(unit)
            if unit_id in derived and not self.p.keyframe(shot_id).is_file():
                self.keyframe_items_skipped_continuity_derived.append(
                    {"unit_id": unit_id, "shot_id": shot_id, "previous_unit_id": derived[unit_id].get("previous_unit_id")})
                continue
            shot = self.shots.get(shot_id) or {}
            spec = shot.get("prompt_spec") or {}
            cast = spec.get("cast") or []
            name_to_id = self.character_name_to_id()
            visible = [row for row in cast
                       if str(row.get("face_visibility")) != "OFFSCREEN_VOICE_ONLY"]
            shot_props = list(spec.get("props") or []) or self.contract_props.get(shot_id) or []
            rows.append({
                "item_id": shot_id,
                "unit_id": unit_id,
                "shot_id": shot_id,
                "media_path": str(self.p.keyframe(shot_id)),
                "expectations": {
                    "entry_state": self.keyframe_entry.get(shot_id) or (spec.get("action") or {}).get("start_state"),
                    "forbidden_completion_state": (spec.get("action") or {}).get("completion_state"),
                    "still_prompt_contract": (spec.get("visual_design") or {}).get("still_prompt_contract"),
                    "cast": [{"character": row.get("character"),
                              "character_id": row.get("character_id"),
                              "screen_slot": row.get("screen_slot"),
                              "depth_plane": row.get("depth_plane"),
                              "face_visibility": row.get("face_visibility"),
                              "entity_presence": row.get("entity_presence")} for row in cast],
                    "required_visible_characters": sorted(
                        {str(row.get("character")) for row in visible if row.get("character")}),
                    "required_visible_character_ids": sorted(
                        {str(row.get("character_id") or name_to_id.get(str(row.get("character")), ""))
                         for row in visible if row.get("character")} - {""}),
                    **ots_expectation(cast),
                    "props": shot_props,
                    "creature_cards": self.seq19_expectations([shot_id]).get("creature_cards") or {},
                    "required_visible_props": sorted(
                        {str(row.get("prop")) for row in shot_props if isinstance(row, dict) and row.get("prop")
                         and not row.get(_shapes.REFERENCE_ONLY)}
                        - engine_module("steady_take").props_out_of_frame({**spec, "props": shot_props})),
                    # ROOM_PROPS_V1 (ROAN "Everyday finds" E02, 2026-12-16): the coat on the chair and the jug on the
                    # table are in the keyframe prompt's start state; the reviewer, shown the shot's own props only,
                    # failed eleven of twelve frames for them and the redo would have taken them out
                    **self.room_props(spec, shot_id),
                    "space": spec.get("space") or {},
                    "required_space_anchors": [
                        (spec.get("space") or {}).get("location"),
                        (spec.get("space") or {}).get("subspace")],
                    "scene_state": spec.get("scene_state") or {},
                    "camera": spec.get("camera"),
                    "camera_start_framing": (unit.get("event_boundary_decision") or {}).get("boundary_class"),
                    "shot_size": shot.get("shot_size"),
                    "axis": shot.get("axis"),
                    "wardrobe": [self._wardrobe_expectation(
                        str(row.get("character_id") or name_to_id.get(str(row.get("character")), "")), spec)
                        for row in visible],
                    "dialogue": spec.get("dialogue") or "",
                    "key_light": (spec.get("visual_design") or {}).get("key_light"),
                    "palette": (spec.get("visual_design") or {}).get("palette") or {},
                    "atmosphere": (spec.get("visual_design") or {}).get("atmosphere"),
                    "negative_prompts": spec.get("negative_prompts") or [],
                    "aspect_ratio": shot.get("aspect_ratio") or "9:16",
                    "resolution": shot.get("resolution") or "720p",
                    **({"fixed_element_rule": _cgp.shot_fixed_element_rule(shot, spec, _cgp.framed_people(visible))}
                       if stamped else {}),
                },
            })
        return rows

    def _unit_first_shot_id(self, unit: dict[str, Any]) -> str:
        keys = unit.get("reference_image_task_keys") or []
        # a hard-continuation unit's first key names the PREVIOUS unit (its real tail), not a shot
        # of this unit; only a key that is an editorial shot decides the first shot
        if keys and (not self.shots or str(keys[0]).split(":")[0] in self.shots):
            return str(keys[0]).split(":")[0]
        shots = unit.get("editorial_shot_ids") or []
        if not shots:
            # anchor-plan rows of a hard-continuation unit carry no shot list; the grouping plan does
            grouped = (getattr(self, "grouping_units", None) or {}).get(str(unit.get("unit_id"))) or {}
            shots = grouped.get("editorial_shot_ids") or []
        return str(shots[0]) if shots else ""

    # ------------------------------------------------------------ action role
    def action_role_items(self) -> list[dict[str, Any]]:
        """One row per unit: the declared initiator / target / props of the unit's
        FIRST editorial shot (its start frame), for the exact-output action-role
        verification.  Everything comes from the authored action block and the
        role_semantic_disambiguation of that shot; nothing is read from the image."""
        rows: list[dict[str, Any]] = []
        name_to_id = self.character_name_to_id()
        # a tail-sourced start frame has no image until the previous unit's real tail is extracted and
        # the S6 rebuild binds it; no reviewer is asked about media that does not exist (E04 1101)
        self.action_role_items_skipped_media_missing = []
        for unit_id, contract in sorted(self.start_frame_units.items()):
            ref = contract.get("reference_path")
            if not (ref and Path(str(ref)).is_file()):
                self.action_role_items_skipped_media_missing.append(unit_id)
                continue
            derived = contract.get("derived_from") or {}
            shot_id = str(derived.get("shot_id") or self._unit_first_shot_id(self.units.get(unit_id) or {}))
            shot = self.shots.get(shot_id) or {}
            spec = shot.get("prompt_spec") or {}
            action = spec.get("action") or {}
            roles = spec.get("role_semantic_disambiguation") or {}
            scene_id = str(shot.get("scene_id") or contract.get("scene_id") or "")
            initiator_id = str(action.get("subject_id") or roles.get("primary_actor_id") or "")
            if not initiator_id and roles.get("primary_actor_entity_id"):
                # an object-only insert declares its prop actor here (Mac line L03 E01 VU-007: the phone-photo POV
                # insert, primary_actor_entity_id PROP-PHONE, went out with an empty initiator ->
                # CONTRACT_INITIATOR_OR_TARGET_UNDECLARED)
                initiator_id = str(roles["primary_actor_entity_id"])
            initiator_kind = str(roles.get("primary_actor_kind") or ("CHARACTER" if initiator_id else "ENVIRONMENT"))
            if not initiator_id:
                if initiator_kind == "ENVIRONMENT":
                    initiator_id = f"SPACE-{scene_id}"
                else:
                    # D-35: a creature/prop subject keeps subject_id "" in the contract (the engine
                    # character_entity_contract rejects non-character ids there); resolve the initiator to the
                    # PROP-* entity whose name equals primary_actor so the action-role evidence is non-empty.
                    actor_name = str(roles.get("primary_actor") or "")
                    for row in spec.get("props") or []:
                        if actor_name and str(row.get("prop") or "") == actor_name:
                            initiator_id = str(row.get("prop_id") or ""); break
                    if not initiator_id:
                        # the editorial manifest drops creature props from the shot row (E04-S03-03 props=[]);
                        # the generation contract's own shot row still carries the PROP-* card
                        c_shots = self.contract.get("shots") or []
                        c_shots = c_shots if isinstance(c_shots, list) else list(c_shots.values())
                        for c_shot in c_shots:
                            if str(c_shot.get("shot_id") or "") != shot_id:
                                continue
                            for row in ((c_shot.get("prompt_spec") or c_shot).get("props") or []):
                                if actor_name and str(row.get("prop") or "") == actor_name:
                                    initiator_id = str(row.get("prop_id") or ""); break
                            break
                    if not initiator_id:
                        for row in self.contract.get("non_character_entities") or []:
                            if actor_name and str(row.get("name") or "") == actor_name:
                                initiator_id = str(row.get("entity_id") or ""); break
                    if not initiator_id:
                        cards = (self.contract.get("props") or {}).get("reference_cards") \
                            if isinstance(self.contract.get("props"), dict) else None
                        for row in cards or []:
                            names = [str(row.get("name") or "")] + [str(a) for a in row.get("aliases") or []]
                            if actor_name and actor_name in names:
                                initiator_id = str(row.get("prop_id") or row.get("id") or row.get("entity_id") or "")
                                break
            target_id = str(action.get("patient_id") or roles.get("action_patient_id") or "")
            if not target_id:
                # ACTION_ROLE_TARGET_V1 (Mac line L01 E01 VU-022, 2026-12-08): 「瘦面魔修右手攥住酒肆魔修左袖」 has no
                # patient_id, so the receiver became the room (TARGET_ENTITY_DECLARATION_MISMATCH); the other person
                # of the shot's interaction, else the in-frame character the contact point / action names, receives it
                inter = action.get("interaction") if isinstance(action.get("interaction"), dict) else {}
                target_id = next((str(c) for c in inter.get("participants") or []
                                  if str(c) and str(c) != initiator_id), "")
                if not target_id:
                    names = sorted(((str(row.get("character") or ""), str(row.get("character_id") or
                                     name_to_id.get(str(row.get("character")), "")))
                                    for row in spec.get("cast") or []), key=lambda x: -len(x[0]))
                    for text in (str(action.get("contact_point") or ""), str(action.get("primary_action") or "")):
                        hit = next((cid for name, cid in names if name and cid and cid != initiator_id and name in text),
                                   "")
                        if hit:
                            target_id = hit
                            break
            # the contract names a fixed surface / place as the receiver when no character
            # receives the action ("X 与 火炕 的接触/反应落点"); the receiver is then the
            # mapped start space itself
            target_kind = "CHARACTER" if target_id else "FIXED_ELEMENT_OR_SPACE"
            if not target_id:
                target_id = f"SPACE-{scene_id}"
            props = [{"prop_id": str(row.get("prop_id") or ""), "prop": str(row.get("prop") or ""),
                      "anchor": row.get("anchor"), "note": row.get("note")}
                     for row in spec.get("props") or []]
            cast = [{"character_id": str(row.get("character_id") or name_to_id.get(str(row.get("character")), "")),
                     "character": row.get("character"), "face_visibility": row.get("face_visibility"),
                     "first_frame_visible": row.get("first_frame_visible", True)}
                    for row in spec.get("cast") or []]
            rows.append({
                "item_id": unit_id,
                "unit_id": unit_id,
                "shot_id": shot_id,
                "media_path": contract.get("reference_path"),
                "expectations": {
                    "scene_id": scene_id,
                    "entry_state": derived.get("entry_state") or shot.get("entry_state"),
                    "primary_action": action.get("primary_action"),
                    "physical_causality": action.get("physical_causality"),
                    "contact_point": action.get("contact_point"),
                    "initiator_entity_id": initiator_id,
                    "initiator_kind": initiator_kind,
                    "initiator_name": roles.get("primary_actor") or "",
                    "target_entity_id": target_id,
                    "target_kind": target_kind,
                    "target_name": roles.get("action_patient") or "",
                    "cast_at_entry": cast,
                    "props": props,
                    "interaction_state_expected_at_start_frame":
                        "PRE_CONTACT (the start frame shows the entry state, before the "
                        "unit's action makes contact) unless entry_state says otherwise",
                },
            })
        return rows

    # ------------------------------------------------------------ start frame
    def _tail_sourced_start_frame(self, unit_id: str) -> Path | None:
        """The materialised start frame of a tail-sourced unit: <keyframes>/<first shot>-keyframe-v1.png of the
        grouping plan's first shot (the same file nalu_pipeline.continuity_derived_units binds), when on disk."""
        shots = (getattr(self, "grouping_units", {}).get(unit_id) or {}).get("editorial_shot_ids") or []
        keyframes = getattr(getattr(self, "p", None), "keyframes", None)
        if not shots or keyframes is None:
            return None
        path = Path(keyframes) / f"{shots[0]}-keyframe-v1.png"
        return path if path.is_file() else None

    def start_frame_items(self) -> list[dict[str, Any]]:
        rows: list[dict[str, Any]] = []
        # continuity-derived units (anchor policy v4) are reviewed at S6 once their start frame
        # is materialised from the previous unit's real tail (see keyframe_items)
        cd: set[str] = set()
        try:
            for a in json.loads(self.p.anchor_plan.read_text(encoding="utf-8")).get("units") or []:
                if str(((a.get("opening_anchor_contract") or {}).get("source")) or "") in TAIL_SOURCED_OPENINGS:
                    cd.add(a["unit_id"])
        except Exception:  # noqa: BLE001
            cd = set()
        self.start_frame_items_skipped_continuity_derived = []
        for unit_id, contract in sorted(self.start_frame_units.items()):
            derived = contract.get("derived_from") or {}
            ref = contract.get("reference_path")
            if unit_id in cd and not (ref and Path(str(ref)).is_file()):
                # the canonical contract set can predate the tail materialisation (built before the previous
                # unit's tail existed), so reference_path stays null although S6 already wrote the derived start
                # frame where nalu_pipeline.tail_sourced_units() looks for it and asks for this review: use that
                # exact file, else the request matched nothing and S6 stopped for good (fleet …0899 E22
                # VU-007/012, 2026-12-01).  The evidence writer takes the request media path when the contract
                # has none.
                ref = self._tail_sourced_start_frame(unit_id)
                if ref is None:
                    self.start_frame_items_skipped_continuity_derived.append(unit_id)
                    continue
            rows.append({
                "item_id": unit_id,
                "unit_id": unit_id,
                "shot_id": derived.get("shot_id"),
                "media_path": str(ref) if ref else ref,
                "expectations": {
                    "entry_state": derived.get("entry_state"),
                    "keyframe_source": derived.get("keyframe_source"),
                    "camera_start_framing": derived.get("camera_start_framing"),
                    "start_frame_must_show_only_entry_state":
                        contract.get("start_frame_must_show_only_entry_state"),
                    "required_visible_characters": contract.get("required_visible_characters") or [],
                    "required_visible_props": contract.get("required_visible_props") or [],
                    "required_space_anchors": contract.get("required_space_anchors") or [],
                    "empty_establishing_frame_expected": contract.get("empty_establishing_frame"),
                    "expected_evidence_ref": contract.get("expected_evidence_ref"),
                },
            })
        return rows

    # ------------------------------------------------------- Q2 video unit
    def submitted_video_field(self, unit_id: str, field: str, default: Any) -> Any:
        """A field (model / resolution) of the video task actually submitted for this unit, read from the
        episode's video transaction manifest; ``default`` when the manifest or the task is absent."""
        cache = getattr(self, "_video_tasks_by_unit", None)
        if cache is None:
            cache = {}
            path = self.p.preprod / f"{self.p.episode}_VIDEO_TRANSACTION_MANIFEST_V1.json"
            try:
                doc = json.loads(Path(path).read_text(encoding="utf-8")) if path and Path(path).is_file() else {}
            except (OSError, ValueError):
                doc = {}
            for task in doc.get("tasks") or []:
                key = str(task.get("unit_id") or task.get("task_key") or "")
                if key:
                    cache[key] = task
            self._video_tasks_by_unit = cache
        value = (cache.get(unit_id) or {}).get(field)
        return value if value not in (None, "") else default

    def video_unit_items(self) -> list[dict[str, Any]]:
        """One row per video unit, for the Q2 VIDEO_ASSEMBLY content review.

        The unit is the paid video asset, so its expectations are the union of
        its editorial shots' declared cast / props / space anchors / wardrobe /
        negative prompts, with the entry state of its FIRST shot and the
        completion state of its LAST shot — which is exactly the state handoff
        ``ACTION-SHOT-DESIGN-AND-STATE-HANDOFF`` is registered to check.
        """
        name_to_id = self.character_name_to_id()
        rows: list[dict[str, Any]] = []
        for plot in self.unit_plot_items():
            unit_id = plot["unit_id"]
            unit = self.grouping_units.get(unit_id) or {}
            anchor = self.units.get(unit_id) or {}
            shot_ids = [str(value) for value in plot["expectations"]["editorial_shot_ids"]]
            cast_rows: list[dict[str, Any]] = []
            visible_names: set[str] = set()
            visible_ids: set[str] = set()
            props: set[str] = set()
            anchors: list[str] = []
            negatives: list[str] = []
            wardrobe: list[dict[str, Any]] = []
            for shot_id in shot_ids:
                spec = (self.shots.get(shot_id) or {}).get("prompt_spec") or {}
                for row in spec.get("cast") or []:
                    if not row.get("character"):
                        continue
                    cast_rows.append({"shot_id": shot_id,
                                      "character": row.get("character"),
                                      "character_id": row.get("character_id"),
                                      "screen_slot": row.get("screen_slot"),
                                      "depth_plane": row.get("depth_plane"),
                                      "face_visibility": row.get("face_visibility")})
                    if str(row.get("face_visibility")) != "OFFSCREEN_VOICE_ONLY":
                        visible_names.add(str(row["character"]))
                        char_id = str(row.get("character_id")
                                      or name_to_id.get(str(row["character"]), ""))
                        if char_id:
                            visible_ids.add(char_id)
                unseen = engine_module("steady_take").props_out_of_frame(spec, whole_shot=True)
                for row in spec.get("props") or []:
                    if row.get("prop") and str(row["prop"]) not in unseen:
                        props.add(str(row["prop"]))
                for value in ((spec.get("space") or {}).values()):
                    if value and str(value) not in anchors:
                        anchors.append(str(value))
                for value in spec.get("negative_prompts") or []:
                    if str(value) not in negatives:
                        negatives.append(str(value))
            for char_id in sorted(visible_ids):
                # the clothes of the unit's own shots: a coat taken off earlier is not missing (ROAN E01, device 0430,
                # 2026-12-16: nine good clips rejected for the raincoat the story had put on a chair)
                worn: list[dict[str, Any]] = []
                for shot_id in shot_ids:
                    spec = (self.shots.get(shot_id) or {}).get("prompt_spec") or {}
                    if not any(char_id in (str(c.get("character_id") or ""), name_to_id.get(str(c.get("character")), ""))
                               for c in spec.get("cast") or []):
                        continue
                    row = self._wardrobe_expectation(char_id, {
                        "wardrobe_state_overrides": spec.get("wardrobe_state_overrides") or {}})
                    if row and all({k: v for k, v in old.items() if k != "shot_ids"} != row for old in worn):
                        worn.append({**row, "shot_ids": [shot_id]})
                    elif row:
                        next(old for old in worn if {k: v for k, v in old.items() if k != "shot_ids"} == row)[
                            "shot_ids"].append(shot_id)
                if len(worn) == 1:
                    worn[0].pop("shot_ids")  # one outfit for the whole unit: the row as it always was
                wardrobe += worn
            first = (self.shots.get(shot_ids[0]) or {}).get("prompt_spec") or {} if shot_ids else {}
            last = (self.shots.get(shot_ids[-1]) or {}).get("prompt_spec") or {} if shot_ids else {}
            expectations = dict(plot["expectations"])
            expectations.update(self.q2_role_location_period(shot_ids))
            expectations.update({
                "shot_count": len(shot_ids),
                "cast": cast_rows,
                "required_visible_characters": sorted(visible_names),
                "required_visible_character_ids": sorted(visible_ids),
                **ots_expectation(cast_rows),
                "required_visible_props": sorted(props),
                "required_space_anchors": anchors,
                "space": first.get("space") or {},
                "scene_state": first.get("scene_state") or {},
                "entry_state": (first.get("action") or {}).get("start_state"),
                "required_completion_state": (last.get("action") or {}).get("completion_state"),
                "camera": first.get("camera"),
                "camera_start_framing": (unit.get("event_boundary_decision") or {}).get(
                    "boundary_class"),
                "wardrobe": wardrobe,
                "key_light": (first.get("visual_design") or {}).get("key_light"),
                "palette": (first.get("visual_design") or {}).get("palette") or {},
                "atmosphere": (first.get("visual_design") or {}).get("atmosphere"),
                "negative_prompts": negatives,
                "start_frame_reference": (anchor.get("start_frame")
                                          or {}).get("reference_path"),
                # the submitted task's aspect: 16:9 for a landscape episode (owner 2026-12-02), else 9:16
                "aspect_ratio": ("16:9" if str(self.submitted_video_field(unit_id, "aspect_ratio", "9:16"))
                                 .strip().lower().replace("x", ":") == "16:9" else "9:16"),
                # the model/resolution actually submitted for this unit (lab E10: MiniMax-H3 via HopsAPI),
                # never a hardcoded legacy default
                "resolution": self.submitted_video_field(unit_id, "resolution", unit.get("resolution") or "720p"),
                "model": self.submitted_video_field(unit_id, "model", unit.get("model") or "seedance-2.0-pro"),
            })
            rows.append({"item_id": unit_id, "unit_id": unit_id,
                         "chronological_index": plot["chronological_index"],
                         "expectations": expectations})
        return rows

    def q2_role_location_period(self, shot_ids: list[str]) -> dict[str, Any]:
        """Post-gen Q2 facts the role / cast / location / period questions compare the clip with (device 1101 E24
        review, 2026-11-23): per shot who acts on whom and which props it names (``action_roles``), the scene's
        place (``scene_location``) and whether the world is pre-modern (``period_setting``)."""
        id_to_name = {cid: name for name, cid in self.character_name_to_id().items()}
        for row in (self.contract or {}).get("character_entities") or []:
            if isinstance(row, dict) and row.get("character_id"):
                id_to_name.setdefault(str(row["character_id"]), str(row.get("canonical_name") or row["character_id"]))
        roles: list[dict[str, Any]] = []
        location_id = ""
        for shot_id in shot_ids:
            spec = (self.shots.get(shot_id) or {}).get("prompt_spec") or {}
            action = spec.get("action") if isinstance(spec.get("action"), dict) else {}
            role = spec.get("role_semantic_disambiguation") if isinstance(spec.get("role_semantic_disambiguation"), dict) else {}
            initiator = str(action.get("initiator_entity_id") or action.get("subject_id") or role.get("primary_actor_id") or "")
            target = str(action.get("target_entity_id") or "")
            props = [str(p.get("prop") or p.get("prop_id")) for p in spec.get("props") or [] if isinstance(p, dict)
                     and (p.get("prop") or p.get("prop_id"))]
            roles.append({"shot_id": shot_id, "action": action.get("primary_action") or "",
                          "initiator": id_to_name.get(initiator, initiator),
                          "target": id_to_name.get(target, target) if target and target != initiator else "",
                          "named_props": props,
                          "prop_holder": id_to_name.get(str(action.get("prop_holder_id") or initiator),
                                                        str(action.get("prop_holder_id") or initiator)) if props else ""})
            location_id = location_id or str(((spec.get("space") or {}) if isinstance(spec.get("space"), dict)
                                              else {}).get("location") or "")
        words = re.sub(r"^(?:(?:LOC|LOCATION|SCENE|PLACE|SET|SPACE)[-_])+", "", location_id, flags=re.IGNORECASE)
        words = " ".join(w for w in re.split(r"[-_\s]+", words) if w).lower()
        try:
            period = engine_module("visual_culture_contract").is_premodern_period(
                (self.contract or {}).get("visual_culture_contract"),
                dialogue_language=(self.contract or {}).get("dialogue_language"))
        except Exception:  # noqa: BLE001
            period = False
        return {"action_roles": roles, "scene_location": {"location_id": location_id, "words": words},
                "period_setting": "PRE_MODERN" if period else "NOT_PRE_MODERN"}

    # --------------------------------------------------------- post-gen plot
    # ------------------------------------------------------- seq=19 contract-holds
    def seq19_expectations(self, shot_ids: list[str]) -> dict[str, Any]:
        """The 'does the contract hold up' facts a reviewer needs for the seq=19 questions
        (E04 review): beat type/outcome, first antagonist action, newly introduced entities,
        declared life states, group counts and creature cards — all read from the generation
        contract + writer manifest, never inferred from media.  Empty values mean 'not declared'."""
        c = self.contract or {}
        manifest = read_json(SCRIPTS / f"{self.episode}_manifest_v1.json", {}) or {}
        ids = [str(x) for x in shot_ids]
        beat_type, outcome, outcome_evidence_in_unit = "", None, None
        for row in manifest.get("structure") or []:
            row_shots = [str(x) for x in row.get("shot_ids") or []]
            if row_shots and set(row_shots) & set(ids):
                beat_type = str(row.get("type") or "")
                outcome = row.get("outcome")
                # If the evidence shot is not in this unit the outcome is visible
                # in a later unit, not this one.  Mark it absent so the reviewer
                # does not incorrectly FAIL a unit that stops at the action phase.
                evidence_shot = str((outcome or {}).get("evidence_shot_id") or "")
                outcome_evidence_in_unit = (
                    (not evidence_shot or evidence_shot in ids) if outcome else None
                )
                break
        first_actions = [g for g in c.get("antagonist_groups") or []
                         if str(g.get("first_action_shot_id")) in ids]
        new_entities = [e for e in c.get("entity_introductions") or []
                        if str(e.get("first_shot_id")) in ids]
        life_states: dict[str, dict[str, str]] = {}
        group_counts: dict[str, Any] = {}
        creature_cards: dict[str, Any] = {}
        cards = {str(r.get("entity_id")): r.get("creature_card")
                 for r in c.get("non_character_entities") or [] if r.get("creature_card")}
        for shot in c.get("shots") or []:
            sid = str(shot.get("shot_id"))
            if sid not in ids:
                continue
            spec = shot.get("prompt_spec") or {}
            for row in spec.get("cast") or []:
                if row.get("life_state"):
                    life_states.setdefault(sid, {})[str(row.get("character_id") or row.get("character"))] = str(row["life_state"])
            if shot.get("group_counts"):
                group_counts[sid] = shot["group_counts"]
            for row in spec.get("props") or []:
                pid = str(row.get("prop_id") or "")
                if pid in cards:
                    creature_cards[pid] = cards[pid]
        return {"beat_type": beat_type, "action_outcome": outcome,
                "action_outcome_evidence_in_unit": outcome_evidence_in_unit,
                "antagonist_first_action": [{"group_id": g.get("group_id"), "member_ids": g.get("member_ids"),
                                             "motive_setup": g.get("motive_setup")} for g in first_actions],
                "new_entities": [{"entity_id": e.get("entity_id"), "setup": e.get("setup"),
                                  "payoff_shot_id": e.get("payoff_shot_id")} for e in new_entities],
                "life_states": life_states, "group_counts": group_counts,
                "creature_cards": creature_cards}

    def unit_plot_items(self) -> list[dict[str, Any]]:
        """One row per video unit: its ordered beats, cast, events and dialogue."""
        rows: list[dict[str, Any]] = []
        ordered = sorted(self.grouping_units.items(),
                         key=lambda kv: str(kv[0]))
        for index, (unit_id, unit) in enumerate(ordered, 1):
            shot_ids = [str(value) for value in unit.get("editorial_shot_ids") or []]
            beats, cast, voices, props, dialogue = [], set(), set(), set(), []
            for shot_id in shot_ids:
                spec = (self.shots.get(shot_id) or {}).get("prompt_spec") or {}
                action = spec.get("action") or {}
                beat = {
                    "shot_id": shot_id,
                    "entry_state": action.get("start_state"),
                    "primary_action": action.get("primary_action"),
                    "completion_state": action.get("completion_state"),
                }
                # FIGHT_DESIGN_V1 (Roger 2026-11-07): a COMBAT beat tells the reviewer what the contact is,
                # so major_event_presence can fail a fight that collapses into a pose after one spark (E15 VU-020)
                if str(action.get("action_kind") or "").strip().upper() == "COMBAT":
                    choreo = action.get("combat_choreography") or {}
                    beat["action_kind"] = "COMBAT"
                    beat["contact_and_force"] = choreo.get("contact_and_force")
                    beat["outcome_state"] = choreo.get("outcome_state")
                beats.append(beat)
                for row in spec.get("cast") or []:
                    if row.get("character"):
                        # OFFSCREEN_VOICE_REVIEW_V1 (ROAN "Everyday finds" E03 VU-006, 2026-12-17): a person planned as
                        # a voice from the next room was "not visible" and the good clip was rejected
                        (voices if str(row.get("face_visibility") or "").upper() == "OFFSCREEN_VOICE_ONLY"
                         else cast).add(str(row["character"]))
                unseen = engine_module("steady_take").props_out_of_frame(spec, whole_shot=True)
                for row in spec.get("props") or []:
                    if row.get("prop") and str(row["prop"]) not in unseen:
                        props.add(str(row["prop"]))
                if str(spec.get("dialogue") or "").strip():
                    dialogue.append({"shot_id": shot_id, "spoken_text": str(spec["dialogue"]).strip()})
            rows.append({
                "item_id": unit_id,
                "unit_id": unit_id,
                "chronological_index": index,
                "expectations": {
                    "scene_id": unit.get("scene_id"),
                    "narrative_beat": unit.get("narrative_beat"),
                    "duration_seconds": unit.get("duration_seconds"),
                    "editorial_shot_ids": shot_ids,
                    "ordered_beats": beats,
                    "principal_characters": sorted(cast),
                    **({"offscreen_voices": sorted(voices - cast)} if voices - cast else {}),
                    "props": sorted(props),
                    "expected_dialogue": dialogue,
                    "chronological_position": f"{index} of {len(ordered)}",
                    **self.seq19_expectations(shot_ids),
                },
            })
        return rows
