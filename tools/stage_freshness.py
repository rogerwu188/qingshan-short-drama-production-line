#!/usr/bin/env python3
"""Stage freshness: which completed stages of the in-flight episode ran on older engine rules?

Owner 2026-12-04: 「能确保目前完成的阶段都是最新引擎规则吗？不想再明天错过某个环节又要等一集了」.  A mid-episode
engine fix (PR #419) landed while a test line had S1-S4 done on the previous pin; nothing checked systematically
which finished stages the fix touched.

* ``ran_on`` -- the engine commit a stage ran on.  ``nalu_pipeline`` records ``engine_sha`` in every stage row it
  executes (``runtime/pipeline_state/<EP>.json``).  Rows written before that, and S1, are dated instead: the engine
  HEAD at that moment, read from the engine checkout's reflog (every pin change is a ``git checkout``).  S1 is the
  paid WRITING (Opus / Codex writer), so it is dated by the writer's own state file
  (``claude_code/<EP>/opus_writer/state.json``) or, without one, by ``<EP>_OUTLINE.md`` -- never by the pipeline S1
  row, which only re-compiles and re-checks the screenplay and re-runs whenever it is edited.
* stale -- a completed stage whose dependencies (``STAGE_DEPENDENCIES`` below: the ONE maintained table) changed
  between ``ran_on`` and the engine now on disk.  ``nalu_pipeline.py`` itself is attributed per section (its
  ``# S<n> -- ...`` headers), the writer contract documents per the sections the Opus writer actually quotes
  (prompt-only changes to writer rules count as S1-stale).
* free stages (``AUTO_REFRESH``: S2 compile / preproduction, re-run together with the free pipeline S1 compile and
  checks) are re-run automatically by ``nalu_pipeline run`` before the next stage it runs, while no keyframe exists
  (after that the S6 rebuild owns the S2 outputs, h3_compile_anchor_freshness.py) -- one STATUS.md line.
* paid stages (S1 writing, S3 images, S4 TTS, S5 images, S6 video) and the S7/S8 review/release stages are never
  redone: fleet status reports them as ``stale_stages: [{stage, ran_on, changed_files_count, est_redo_credits}]``
  and STATUS.md gets one line, so the maintainer decides whether to restart the episode.  No gate: nothing here
  blocks anything.

CLI (free, read-only):  stage_freshness.py check --episode E01 [--json]
"""
from __future__ import annotations

import argparse
import fnmatch
import json
import os
import re
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

STAGES = ("S1", "S2", "S3", "S4", "S5", "S6", "S7", "S8")
PAID = ("S1", "S3", "S4", "S5", "S6")        # never auto-redone
AUTO_REFRESH = ("S2",)                        # free + deterministic: re-run before the next stage
REFRESH_PIPELINE_STAGES = ("S1", "S2")        # what an S2 refresh re-runs (pipeline S1 = free compile + checks)
DONE = ("PASS", "SKIPPED_ALREADY_PASS")
PIPELINE = "lines/nalu/runtime/tools/nalu_pipeline.py"
RT = "lines/nalu/runtime/tools/"

# --------------------------------------------------------------------------------------------------------------- #
# THE table: stage -> engine paths its tools depend on (repo-relative fnmatch patterns).  A dict entry narrows a
# document to the sections a stage reads (("section", start, stop) = heading lines like opus_screenplay_writer's
# _section; ("between", a, b) = text between two markers).  nalu_pipeline.py is attributed separately, per section
# (PIPELINE_SECTIONS).  tools/tests/test_stage_freshness.py fails when a path here no longer exists.
# --------------------------------------------------------------------------------------------------------------- #
STAGE_DEPENDENCIES: dict[str, tuple[Any, ...]] = {
    "S1": (  # writer (paid): Opus / Codex writing, its rules, self-checks and the series planner
        RT + "opus_screenplay_writer.py", RT + "screenplay_checks.py", RT + "adaptation_planner.py",
        RT + "script_pacing_check.py", RT + "script_review.py", RT + "nalu_writer_selfcheck_seq29.py",
        RT + "static_design_gate.py", RT + "bili_adaptation_check.py",
        "tools/writer_capability.py", "tools/storyclaw_writer_workflow.py", "tools/script_structure_contract_gate.py",
        "tools/dialogue_register_gate.py", "tools/continuity_state_contract_gate.py", "tools/direction_policy_gate.py",
        "configs/DIRECTION_POLICY_V1.json", "lines/nalu/runtime/configs/BGM_MOOD_PALETTE_V2.json",
        "docs/knowledge/SCREENPLAY_FORMAT_V1.md", "docs/knowledge/H3_SCRIPT_ADAPTATION_GUIDE.md",
        "docs/knowledge/screenwriter_brief/*",  # what the screenwriter is sent
        "docs/knowledge/LANDSCAPE_16x9_CRAFT_V1.md", "tools/tests/fixtures/screenplay_e25/*",
        "workflow/claude_writer_agent/*.md",
        {"path": "skills/nalu-claude-code/CLAUDE_CODE_PRODUCTION.md",
         "parts": (("section", "## 2.0", "## 2. "),
                   ("between", "<!-- BILI_V1_SCREENPLAY_V1:BEGIN -->", "<!-- BILI_V1_SCREENPLAY_V1:END -->"))},
        {"path": "agent_factory/storyclaw_portable/WRITER_CONTRACT.md",
         "parts": (("section", "## Adapt for viewers", "## Camera grammar"),)},
    ),
    "S2": (  # screenplay compile + director pass + preproduction build (free)
        RT + "screenplay_compile.py", RT + "director_pass.py", RT + "build_nalu_preproduction.py",
        RT + "build_episode_asset_requirements.py", RT + "extend_global_space_map.py", RT + "nalu_prompt_rules.py",
        RT + "scene_location_lock.py", RT + "continuity_plan.py", RT + "craft_profile.py", RT + "render_style.py",
        RT + "visual_culture_defaults.py",
        "tools/h3_scene_chunk.py", "tools/camera_grammar_policy.py",
        # the runtime modules h3_scene_chunk / screenplay_compile load (_runtime_module): a fight-word change in
        # action_beats regroups the chunks, so S2 must refresh before S5 draws the start frames (.23 E01, 2026-12-29:
        # #737 regrouped S03 after the update, S5 drew the old grouping, S6 bound S03-03/S03-12 that were never drawn)
        RT + "action_beats.py", RT + "action_kinds.py", RT + "likeness_guard.py",
    ),
    "S3": (  # identity plates / sheets / cards (paid images)
        RT + "bootstrap_identity_cards.py", RT + "identity_qa_lock.py", RT + "character_distinctness.py",
        RT + "character_reference_sheet.py", RT + "library_lock_non_plate.py", RT + "generate_period_look.py",
        "tools/submit_giggle_character_asset_plan.py", "tools/harvest_giggle_image_batch.py",
        "tools/initial_asset_library.py", "tools/image_model_policy.py", "tools/hopsapi_image_client.py",
        "tools/character_identity_admission_gate.py",
    ),
    "S4": (  # voices (paid TTS)
        RT + "bootstrap_voice_references.py", RT + "build_voice_cast.py", RT + "voice_gender.py",
        "tools/storyclaw_audio_provider.py", "tools/upload_giggle_asset.py", "tools/dialogue_voice_metrics.py",
        "tools/voice_over_narration.py",
    ),
    "S5": (  # keyframe manifest + prompts + images (paid images)
        RT + "build_keyframe_manifest.py", RT + "keyframe_q1_builder.py", RT + "scene_location_still.py",
        RT + "stamp_reviewed_keyframe_requests.py", RT + "storyboard_review.py", RT + "start_frame_evidence_writer.py",
        RT + "prompt_batch_qa.py", RT + "prompt_batch_register.py", RT + "prompt_batch_hint.py",
        "tools/submit_giggle_image_manifest.py", "tools/harvest_giggle_image_batch.py",
        "tools/keyframe_entry_state_gate.py", "tools/keyframe_entry_scene_projection.py",
        "tools/attach_keyframe_prompt_batch_finalization.py", "tools/shot_media_admission_gate.py",
        "tools/image_model_policy.py", "tools/hopsapi_image_client.py", "tools/plain_props_policy.py",
        "tools/visual_culture_contract.py", "tools/provider_reference_exclusions.py",
        "skills/nalu-claude-code/scripts/prompt_batch_prepare.sh",
    ),
    "S6": (  # H3 compile / prompt builders / submit (paid video)
        "tools/compile_grouped_seedance_manifest.py", "tools/minimax_h3_*.py", "tools/h3_*.py",
        "tools/submit_giggle_video_manifest_v2.py", "tools/poll_giggle_submit_report.py",
        "tools/hopsapi_video_client.py", "tools/video_prompt_compiler.py", "tools/reroll_cost_guard.py",
        "tools/production_video_submission_gate.py",
        RT + "stamp_reviewed_video_requests.py", RT + "prompt_batch_finalize.py", RT + "nalu_video_model.py",
        RT + "burn_clean_start_frame.py", RT + "action_role_evidence_writer.py", RT + "q2_auto_redo.py",
        RT + "scene_chunk_qa.py", RT + "video_q2_builder.py", RT + "post_generation_qa_runner.py",
        "skills/nalu-claude-code/scripts/plan_compile.sh",
    ),
    "S7": (  # assembly / subtitles / burn / audio / final review (free media + LLM review: report only)
        RT + "build_burnin_subtitles.py", RT + "build_final_cut_speaker_map.py", RT + "final_cut_*.py",
        RT + "clip_lockoff_stabilize.py", RT + "unit_recut.py", RT + "final_audience_review.py",
        RT + "final_fix_round.py", RT + "nalu_opening_title.py", RT + "nalu_selective_bgm.py",
        RT + "nalu_bgm_default.py", RT + "bgm_cue_shaping.py", RT + "bgm_library.py", RT + "foley_sfx_layer.py",
        RT + "contract_shapes.py",
        RT + "final_qa_evidence_bundle.py", RT + "subtitle_text_match.py",
        "tools/render_portable_timeline.py", "tools/build_agentcut_from_admitted_storyboard_sources.py",
        "tools/burned_text_*.py", "tools/verify_burned_subtitles.py", "tools/level_native_release_audio.py",
        "tools/s7_*.py", "tools/final_cut_audience_*.py", "tools/craft_metrics.py", "tools/performance_cut.py",
        "tools/push_in_compensation.py", "tools/silent_unit_stray_speech.py", "tools/audio_cut_overlap.py",
        "tools/assembly_audio_continuity_policy.py", "tools/measured_edit_*.py",
        "tools/native_audio_loudness_contract.py", "tools/dialogue_*_trim.py", "tools/dialogue_jcut.py",
        "tools/dialogue_leading_burst.py", "tools/dialogue_sound_bridge.py",
    ),
    "S8": (  # checkpoint / release / publish (report only)
        RT + "knowledge_sync.py", "tools/ad_tail_insert.py", "tools/ad_tail_package.py",
        "skills/nalu-claude-code/scripts/publish_x2c_matrix.py", "skills/nalu-claude-code/scripts/publish_x2creel.py",
        "skills/nalu-claude-code/scripts/make_endcard.py",
    ),
}
# Resource-only changes (owner 2026-12-04, after #421 flagged E01 S4/S5 STALE "est redo 4646 cr"): changes that only
# change HOW MUCH machine a stage uses -- concurrency, threads, worker counts, low-memory paths, locks -- never make a
# completed stage stale.  Three ways to say so, all kept in this one table:
#   * a commit message trailer ``Stage-Freshness: resource-only`` (preferred for new commits);
#   * RESOURCE_ONLY_COMMITS: commits merged before the trailer existed (full sha -> why);
#   * RESOURCE_ONLY_PATHS: files that are resource plumbing by construction (fnmatch patterns).
# A file changed by BOTH a resource-only and a normal commit still counts (via the normal commit).
RESOURCE_ONLY_TRAILER = re.compile(r"^Stage-Freshness:\s*resource-only\s*$", re.I | re.M)
RESOURCE_ONLY_COMMITS: dict[str, str] = {
    "cb841f5eb68bba2caa43fb8e17e773adc4b8013c": "#421 NALU_LOWMEM: workers, ffmpeg threads, QA process isolation + lock",
    "bf6e7fa329ed9879c94026abff7de95fd1074411": "#424 low-memory render: split video/audio inputs, malloc_trim",
}
RESOURCE_ONLY_PATHS: tuple[str, ...] = (RT + "nalu_lowmem.py", "tools/nalu_memprof*.py")

# nalu_pipeline.py section (its own ``# S<n> ...`` header) -> freshness stage.  The pipeline's S1 section (compile,
# director pass, script checks; free) counts for S2 -- an S2 refresh re-runs it.  Code before the S1 header (Ctx,
# budget, helpers) and after S8 (dispatch, CLI) is shared plumbing and is not attributed.
PIPELINE_SECTIONS = {"S1": "S2", "S2": "S2", "S3": "S3", "S4": "S4", "S5": "S5", "S6": "S6", "S7": "S7", "S8": "S8"}


# ------------------------------------------------------------------------------------------------------------- git
def _git(engine: Path, *args: str, timeout: int = 30) -> str | None:
    try:
        done = subprocess.run(["git", "-C", str(engine), *args], capture_output=True, text=True, timeout=timeout)
    except (OSError, subprocess.SubprocessError):
        return None
    return done.stdout if done.returncode == 0 else None


def engine_head(engine: Path) -> str:
    return (_git(engine, "rev-parse", "HEAD") or "").strip()


def head_history(engine: Path) -> list[tuple[float, str]]:
    """[(unix time, sha)] of the engine checkout's HEAD moves, newest first (git reflog)."""
    out = _git(engine, "log", "-g", "--format=%H %gd", "--date=unix", "HEAD") or ""
    rows: list[tuple[float, str]] = []
    for line in out.splitlines():
        m = re.match(r"([0-9a-f]{40}) \S*@\{(\d+)\}", line.strip())
        if m:
            rows.append((float(m.group(2)), m.group(1)))
    return rows


def head_at(history: list[tuple[float, str]], when: float | None) -> str | None:
    """The engine HEAD at ``when`` (None when the reflog does not reach back that far)."""
    if when is None:
        return None
    for at, sha in history:  # newest first
        if at <= when:
            return sha
    return None


def _when(value: Any) -> float | None:
    try:
        return datetime.fromisoformat(str(value).replace("Z", "+00:00")).astimezone(timezone.utc).timestamp()
    except (TypeError, ValueError):
        return None


def _mtime(path: Path) -> float | None:
    try:
        return path.stat().st_mtime
    except OSError:
        return None


# ------------------------------------------------------------------------------------------------- attribution
def _extract(text: str, parts: tuple[tuple[str, str, str], ...]) -> str:
    out: list[str] = []
    for kind, a, b in parts:
        if kind == "between":
            i = text.find(a)
            j = text.find(b, i + len(a)) if i >= 0 else -1
            out.append(text[i + len(a):j].strip() if i >= 0 and j > i else "")
            continue
        lines, on, chunk = text.splitlines(), False, []
        for ln in lines:
            if not on and ln.startswith(a):
                on = True
            elif on and b and ln.startswith(b):
                break
            if on:
                chunk.append(ln)
        out.append("\n".join(chunk).strip())
    return "\n\x00\n".join(out)


def pipeline_sections(text: str) -> list[str | None]:
    """Per line (0-based) of nalu_pipeline.py: the pipeline stage section it belongs to (None = shared code)."""
    lines = text.splitlines()
    cur: str | None = None
    out: list[str | None] = []
    seen_s8 = False
    for i, ln in enumerate(lines):
        if i and re.match(r"^# -{20,}", lines[i - 1]) and re.match(r"^# \S", ln):
            m = re.match(r"# (S\d)\b", ln)
            if m:
                cur = m.group(1)
                seen_s8 = seen_s8 or cur == "S8"
            elif seen_s8:
                cur = None  # dispatch table / status / CLI after S8: shared
        out.append(cur)
    return out


def _hunk_lines(diff: str) -> tuple[list[int], list[int]]:
    old: list[int] = []
    new: list[int] = []
    for m in re.finditer(r"^@@ -(\d+)(?:,(\d+))? \+(\d+)(?:,(\d+))? @@", diff, re.M):
        a, na, b, nb = int(m.group(1)), int(m.group(2) or 1), int(m.group(3)), int(m.group(4) or 1)
        old += list(range(a, a + na)) or [a]
        new += list(range(b, b + nb)) or [b]
    return old, new


class Changes:
    """Engine files changed between two commits, attributed to freshness stages (cached per pair)."""

    def __init__(self, engine: Path) -> None:
        self.engine = Path(engine)
        self._cache: dict[tuple[str, str], dict[str, list[str]] | None] = {}

    def by_stage(self, old: str, new: str) -> dict[str, list[str]] | None:
        key = (old, new)
        if key not in self._cache:
            self._cache[key] = self._compute(old, new)
        return self._cache[key]

    def _show(self, sha: str, path: str) -> str:
        return _git(self.engine, "show", f"{sha}:{path}") or ""

    def resource_only_commits(self, old: str, new: str) -> tuple[set[str], set[str]] | None:
        """(resource-only, other) non-merge commits in ``old..new``; None when git cannot tell."""
        out = _git(self.engine, "log", "--no-merges", "--format=%H%x1f%B%x1e", f"{old}..{new}", timeout=60)
        if out is None:
            return None
        resource, other = set(), set()
        for rec in out.split("\x1e"):
            sha, _, body = rec.strip().partition("\x1f")
            if not sha:
                continue
            (resource if sha in RESOURCE_ONLY_COMMITS or RESOURCE_ONLY_TRAILER.search(body) else other).add(sha)
        return resource, other

    def _path_commits(self, old: str, new: str, path: str) -> list[str]:
        out = _git(self.engine, "log", "--no-merges", "--format=%H", f"{old}..{new}", "--", path, timeout=60) or ""
        return [ln.strip() for ln in out.splitlines() if ln.strip()]

    def _pipeline_hits(self, pairs: list[tuple[str, str]]) -> set[str]:
        hit: set[str] = set()
        for a, b in pairs:
            diff = _git(self.engine, "diff", "-U0", a, b, "--", PIPELINE, timeout=60) or ""
            old_lines, new_lines = _hunk_lines(diff)
            for sha, nums in ((a, old_lines), (b, new_lines)):
                sections = pipeline_sections(self._show(sha, PIPELINE))
                for n in nums:
                    sec = sections[n - 1] if 0 < n <= len(sections) else None
                    if sec in PIPELINE_SECTIONS:
                        hit.add(PIPELINE_SECTIONS[sec])
        return hit

    def _compute(self, old: str, new: str) -> dict[str, list[str]] | None:
        names = _git(self.engine, "diff", "--name-only", old, new, timeout=60)
        if names is None:
            return None  # a commit the checkout does not have: unknown, never guessed
        changed = [n.strip() for n in names.splitlines() if n.strip()]
        commits = self.resource_only_commits(old, new)
        resource = commits[0] if commits else set()
        out: dict[str, list[str]] = {sid: [] for sid in STAGES}
        for path in changed:
            if any(fnmatch.fnmatchcase(path, pat) for pat in RESOURCE_ONLY_PATHS):
                continue
            touching = self._path_commits(old, new, path) if resource else []
            semantic = [c for c in touching if c not in resource]
            if resource and touching and not semantic:
                continue  # only resource-only commits changed it
            if path == PIPELINE:
                # attribute per semantic commit when resource-only commits touched it too, else the whole range
                pairs = ([(f"{c}^", c) for c in semantic] if resource and touching and len(semantic) < len(touching)
                         else [(old, new)])
                for sid in sorted(self._pipeline_hits(pairs)):
                    out[sid].append(f"{PIPELINE}#{sid}")
                continue
            for sid, deps in STAGE_DEPENDENCIES.items():
                for dep in deps:
                    if isinstance(dep, dict):
                        if path == dep["path"] and (_extract(self._show(old, path), dep["parts"])
                                                    != _extract(self._show(new, path), dep["parts"])):
                            out[sid].append(path)
                            break
                    elif fnmatch.fnmatchcase(path, dep):
                        out[sid].append(path)
                        break
        return out


# ------------------------------------------------------------------------------------------------- evaluation
def _read_json(path: Path) -> Any:
    try:
        return json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def writer_time(engine: Path, runtime: Path, episode: str) -> float | None:
    """When the paid writing of S1 last ran: the Opus writer's state file, else the episode outline."""
    for path in (Path(runtime) / "claude_code" / episode / "opus_writer" / "state.json",
                 Path(engine) / "workflow" / "claude_writer_agent" / "scripts" / f"{episode}_OUTLINE.md"):
        t = _mtime(path)
        if t is not None:
            return t
    return None


#: ledger statuses of runs that planned but never spent (TIME_LEDGER ``credits`` is the run's PLANNED credits)
_DRY_STATUSES = ("DRY_PLANNED", "DRY_RUN", "PLANNED")


def _store_spend(engine: Path, episode: str, store: str, match) -> float | None:
    """Provider-charged credits (``provider_cost_credits``) of the episode's transactions in one durable store,
    parked / stale archives included (they were paid); None when no transaction records a charge."""
    folder = Path(engine) / "workflow" / "tasks" / store / episode
    total, seen = 0.0, False
    for path in (folder.rglob("*.json") if folder.is_dir() else []):
        row = _read_json(path)
        if not isinstance(row, dict) or not match(str(row.get("task_key") or path.name.split("__")[0])):
            continue
        value = row.get("provider_cost_credits")
        if isinstance(value, (int, float)) and not isinstance(value, bool):
            total, seen = total + float(value), True
    return total if seen else None


def _ledger_spend(engine: Path, episode: str, sid: str) -> float:
    """Credits of the stage's runs that actually submitted (TIME_LEDGER.jsonl, DRY_PLANNED runs excluded: they
    re-plan the same work every attempt -- 焚骨宴 E01 S5 summed 14 dry plans of 330 into "4646 cr")."""
    work = Path(os.environ.get("NALU_WORK_ROOT") or Path(engine) / "workflow" / "nalu")
    total = 0.0
    try:
        lines = (work / episode / "TIME_LEDGER.jsonl").read_text(encoding="utf-8").splitlines()
    except OSError:
        return 0.0
    for line in lines:
        try:
            event = json.loads(line)
        except ValueError:
            continue
        if not isinstance(event, dict) or event.get("stage") != sid:
            continue
        if str(event.get("status") or "").upper().startswith(_DRY_STATUSES):
            continue
        if isinstance(event.get("credits"), (int, float)):
            total += float(event["credits"])
    return total


def _is_keyframe_key(key: str) -> bool:
    return "KEYFRAME" in key.upper()


#: paid stage -> (durable store, task-key filter) of its provider charges
_STAGE_STORES = {
    "S3": ("giggle_submit_transactions", lambda key: not _is_keyframe_key(key)),
    "S5": ("giggle_submit_transactions", _is_keyframe_key),
    "S6": ("giggle_video_submit_transactions", lambda key: True),
}


def est_redo_credits(engine: Path, runtime: Path, episode: str, sid: str, row: dict[str, Any]) -> float:
    """What redoing the stage would roughly cost = what the stage actually spent: S1 = the writer's LLM credits
    (budget ledger); S3/S5/S6 = the provider charges in the durable transaction stores; else (S4, or no charge
    recorded) the credits of the stage's runs that submitted (TIME_LEDGER, dry plans excluded), else the row's
    planned credits; S2/S7/S8 0."""
    if sid == "S1":
        ledger = _read_json(Path(runtime) / "runtime" / "budget" / "ledger.json") or {}
        rows = [r for r in ledger.get("entries") or [] if r.get("episode") == episode
                and isinstance(r.get("llm_writer_credits"), (int, float))]
        return round(float(rows[-1]["llm_writer_credits"]), 2) if rows else 0.0
    if sid not in PAID:
        return 0.0
    if sid in _STAGE_STORES:
        store, match = _STAGE_STORES[sid]
        spent = _store_spend(engine, episode, store, match)
        if spent is not None:
            return round(spent, 2)
    return round(_ledger_spend(engine, episode, sid) or float(row.get("planned_credits") or 0), 2)


def keyframes_exist(engine: Path, episode: str) -> bool:
    work = Path(os.environ.get("NALU_WORK_ROOT") or Path(engine) / "workflow" / "nalu")
    folder = work / episode / "preproduction" / "keyframes"
    return folder.is_dir() and any(folder.glob("*.png"))


def evaluate(engine: Path, runtime: Path, episode: str, *, head: str | None = None,
             changes: Changes | None = None) -> dict[str, Any]:
    """Freshness of every completed stage of ``episode`` against the engine on disk.  Never raises."""
    engine, runtime = Path(engine), Path(runtime)
    result: dict[str, Any] = {"episode": episode, "head": "", "stale_stages": [], "auto_refresh": [], "fresh": [],
                              "unknown": []}
    try:
        head = head or engine_head(engine)
        state = _read_json(runtime / "runtime" / "pipeline_state" / f"{episode}.json") or {}
        stages = state.get("stages") or {}
        if not head or not stages:
            return result
        result["head"] = head[:12]
        history = head_history(engine)
        changes = changes or Changes(engine)
        for sid in STAGES:
            row = stages.get(sid) or {}
            if row.get("status") not in DONE:
                continue
            if sid == "S1":
                ran_on = head_at(history, writer_time(engine, runtime, episode)) or row.get("engine_sha")
            else:
                ran_on = row.get("engine_sha") or head_at(history, _when(row.get("finished_at")))
            if not ran_on:
                result["unknown"].append(sid)
                continue
            if ran_on == head:
                result["fresh"].append(sid)
                continue
            by_stage = changes.by_stage(ran_on, head)
            if by_stage is None:
                result["unknown"].append(sid)
                continue
            files = by_stage.get(sid) or []
            if not files:
                result["fresh"].append(sid)
                continue
            entry = {"stage": sid, "ran_on": ran_on[:12], "changed_files_count": len(files),
                     "changed_files": files[:8],
                     "est_redo_credits": est_redo_credits(engine, runtime, episode, sid, row)}
            if sid in AUTO_REFRESH:
                s6_done = (stages.get("S6") or {}).get("status") in DONE
                if s6_done:
                    continue  # the video is made: a stale S2 can only matter through S6, reported on its own
                if keyframes_exist(engine, episode):
                    continue  # S6 rebuilds S2 with keyframes (h3_compile_anchor_freshness): it will be fresh
                result["auto_refresh"].append(entry)
            else:
                entry["kind"] = "paid" if sid in PAID else "review"
                result["stale_stages"].append(entry)
    except Exception as exc:  # noqa: BLE001 -- a report helper never breaks its caller
        result["error"] = f"{type(exc).__name__}: {exc}"
    return result


# ------------------------------------------------------------------------------------------------------ STATUS
def status_note(runtime: Path, line: str, key: str) -> bool:
    """Append ``- <utc> <line>`` to series/STATUS.md once per ``key``; True when written."""
    path = Path(runtime) / "series" / "STATUS.md"
    try:
        if path.is_file() and key in path.read_text(encoding="utf-8", errors="replace"):
            return False
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("a", encoding="utf-8") as fh:
            fh.write(f"- {datetime.now(timezone.utc).strftime('%Y-%m-%d %H:%MZ')} {line}\n")
        return True
    except OSError:
        return False


def note_stale(runtime: Path, report: dict[str, Any]) -> int:
    """One STATUS.md line per stale paid/review stage and engine: the maintainer decides; nothing is redone."""
    written = 0
    head = str(report.get("head") or "")[:7]
    for row in report.get("stale_stages") or []:
        key = f"{report['episode']} {row['stage']} STALE ran_on {row['ran_on'][:7]} engine {head}"
        line = (f"{key}: {row['changed_files_count']} dependency file(s) changed, est redo "
                f"{row['est_redo_credits']} cr -- not redone automatically, maintainer decides")
        written += status_note(runtime, line, key)
    return written


# ---------------------------------------------------------------------------------------------------------- CLI
def _roots(args: argparse.Namespace) -> tuple[Path, Path]:
    home = Path.home()
    engine = Path(args.engine or os.environ.get("NALU_ENGINE_ROOT") or home / "nalu_engine").expanduser()
    runtime = Path(args.runtime or os.environ.get("NALU_RUNTIME_ROOT") or home / "nalu_runtime").expanduser()
    return engine, runtime


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = parser.add_subparsers(dest="cmd", required=True)
    check = sub.add_parser("check", help="report stale completed stages of one episode (read-only)")
    check.add_argument("--episode", required=True)
    check.add_argument("--engine")
    check.add_argument("--runtime")
    check.add_argument("--json", action="store_true")
    args = parser.parse_args(argv)
    engine, runtime = _roots(args)
    report = evaluate(engine, runtime, args.episode)
    if args.json:
        print(json.dumps(report, ensure_ascii=False, indent=2))
        return 0
    print(f"{args.episode} engine {report.get('head') or '?'}  fresh={','.join(report['fresh']) or '-'}"
          f"  unknown={','.join(report['unknown']) or '-'}")
    for row in report["auto_refresh"]:
        print(f"  {row['stage']} STALE (free, auto-refresh before the next stage) ran_on {row['ran_on']}: "
              f"{row['changed_files_count']} file(s) {row['changed_files']}")
    for row in report["stale_stages"]:
        print(f"  {row['stage']} STALE ({row['kind']}, NOT redone) ran_on {row['ran_on']}: "
              f"{row['changed_files_count']} file(s), est redo {row['est_redo_credits']} cr {row['changed_files']}")
    if not report["auto_refresh"] and not report["stale_stages"]:
        print("  no stale completed stage")
    return 0


if __name__ == "__main__":
    sys.exit(main())
