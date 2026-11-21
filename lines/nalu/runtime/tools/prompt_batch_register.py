#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""prompt_batch_register.py — register the whole-batch prompt execution for one episode.

tools/episode_prompt_batch_gate.py (engine, 2026-09-08) refuses every paid image/video POST
until the episode's complete prompt batch is registered in
``workflow/production_line/EPISODE_PROMPT_BATCH_POLICY.json`` and every unit row carries
``keyframe_prompt``, ``video_prompt`` and ``prompt_qa`` references whose files exist, whose
SHA-256 match, and whose QA receipt is PASS with cross-unit continuity checked.

This tool only assembles the batch manifest and the policy entry from files that already exist:

* keyframe_prompt  — the keyframe prompt of the unit's first editorial shot, exactly the file
                     the keyframe image manifest binds (``prompt_file`` / ``prompt_sha256``);
* video_prompt     — the planned provider prompt compiled with engine patch e13
                     (``--planning-only``), ``planned_video_prompts/<unit>.txt``;
* prompt_qa        — the receipt written by ``prompt_batch_qa.py`` after a Claude reviewer
                     actually read both prompts and the cross-unit context.  A missing receipt is
                     left missing; the gate then HOLDs, which is the correct answer.

Nothing here performs or fabricates creative QA.
"""
from __future__ import annotations
import sys as _sys, pathlib as _pathlib
_sys.path.insert(0, str(_pathlib.Path(__file__).resolve().parents[0]))  # nalu_paths lives in tools/
import nalu_paths as _np  # portable ENGINE_ROOT / RUNTIME_ROOT / VENV_PYTHON (env or auto-detect)

import argparse
import copy
import hashlib
import json
import os
import sys
from datetime import datetime, timezone
from pathlib import Path

ENGINE = Path(f"{_np.ENGINE_ROOT}")
RUNTIME = Path(f"{_np.RUNTIME_ROOT}")
WORK = Path(_np.WORK_ROOT).expanduser().resolve()  # one definition in nalu_paths (was <runtime>/workflow/nalu here only)


def sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def rel(path: Path) -> str:
    resolved = path.resolve()
    try:
        return str(resolved.relative_to(ENGINE.resolve()))
    except ValueError:
        return str(resolved)


def archive_external_prompt(path: Path, expected_sha: str, pre: Path) -> Path:
    """Keep exact reviewed bytes inside the runtime, without widening gate trust.

    Repair authors may work outside the engine/runtime. S6 reuses their prompt
    as evidence, not as a new image request. Preserve the original manifest and
    use a content-addressed copy; an existing corrupt copy must never be hidden.
    """
    if any(path.resolve().is_relative_to(base.resolve()) for base in (ENGINE, RUNTIME)):
        return path
    content = path.read_bytes()
    if hashlib.sha256(content).hexdigest() != expected_sha:
        raise ValueError("EXTERNAL_PROMPT_SOURCE_SHA_MISMATCH")
    target = pre / "registered_prompt_sources" / f"{expected_sha}.txt"
    if not any(target.resolve().is_relative_to(base.resolve()) for base in (ENGINE, RUNTIME)):
        target = RUNTIME / "runtime/registered_prompt_sources" / f"{expected_sha}.txt"
    if not target.resolve().is_relative_to(RUNTIME.resolve()) and not target.resolve().is_relative_to(ENGINE.resolve()):
        raise ValueError("PROMPT_ARCHIVE_OUTSIDE_RUNTIME")
    target.parent.mkdir(parents=True, exist_ok=True)
    try:
        with target.open("xb") as stream:
            stream.write(content)
    except FileExistsError:
        pass
    if sha(target) != expected_sha:
        raise ValueError("PROMPT_ARCHIVE_SHA_MISMATCH")
    return target

MONOLOGUE_REUSE_MODE = "MONOLOGUE_SAME_SETUP_KEYFRAME_REUSE"


def monologue_reuse_sources(keyframe_manifest_path: Path) -> dict:
    """shot_id -> its MONOLOGUE_SAME_SETUP_KEYFRAME_REUSE row from the keyframe manifest report's
    decision_table (build_keyframe_manifest.monologue_keyframe_reuse).  Empty when there is no report."""
    report_path = keyframe_manifest_path.with_name(keyframe_manifest_path.stem + "_report.json")
    try:
        table = json.loads(report_path.read_text(encoding="utf-8")).get("decision_table") or []
    except (OSError, ValueError, AttributeError):
        return {}
    return {str(r.get("shot_id")): r for r in table
            if isinstance(r, dict) and r.get("reuse_mode") == MONOLOGUE_REUSE_MODE and r.get("reuse_source")}


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--episode", required=True)
    ap.add_argument("--execution-id", required=True)
    ap.add_argument("--qa-dir", required=True, help="directory of <unit_id>.json prompt QA receipts (may be incomplete)")
    ap.add_argument("--report", required=True)
    ap.add_argument("--s5-repair-plan", help="Existing evidence-bound execution-only S5 repair; never authorizes S6")
    args = ap.parse_args()
    ep = args.episode
    os.environ.setdefault("NALU_RUNTIME_ROOT", str(RUNTIME))
    pre = WORK / ep / "preproduction"
    grouping = json.loads((pre / f"{ep}_VIDEO_UNIT_GROUPING_PLAN_V1.json").read_text(encoding="utf-8"))
    keyframe_candidates = [
        pre / f"{ep}_KEYFRAME_IMAGE_MANIFEST_V1.json",
        pre / f"{ep}_KEYFRAME_IMAGE_MANIFEST_V2_DEDICATED_GPT_V2.json",
        pre / f"{ep}_KEYFRAME_IMAGE_MANIFEST_V2_DEDICATED_GPT.json",
    ]
    keyframe_manifest_path = next((p for p in keyframe_candidates if p.is_file()), None)
    if keyframe_manifest_path is None:
        raise FileNotFoundError(f"no keyframe manifest found under {pre}")
    keyframes = json.loads(keyframe_manifest_path.read_text(encoding="utf-8"))
    repair_scope = None
    if args.s5_repair_plan:
        if str(ENGINE) not in sys.path:
            sys.path.insert(0, str(ENGINE))
        from tools.s5_keyframe_repair import prepare, require
        plan_path = Path(args.s5_repair_plan).resolve()
        marker = keyframes.get("s5_execution_repair") or {}
        require(marker.get("path") == str(plan_path) and marker.get("sha256") == sha(plan_path),
                "REGISTER_PLAN_NOT_PREPARED")
        require(Path(marker["manifest_path"]).resolve() == keyframe_manifest_path.resolve(),
                "REGISTER_MANIFEST_MISMATCH")
        verified, repair_scope = prepare(
            plan_path, episode=ep, contract_path=Path(marker["contract_path"]),
            manifest_path=keyframe_manifest_path, keyframe_dir=Path(marker["keyframe_dir"]),
            transaction_dir=ENGINE / "workflow/tasks/giggle_submit_transactions" / ep,
            harvest_status_path=Path(marker["harvest_status_path"]))
        require(verified == keyframes, "REGISTER_OVERLAY_NOT_MATERIALIZED")
    planned_index = json.loads((pre / f"{ep}_GROUPED_SEEDANCE_MANIFEST_PLANNING_V1.planned_prompts.json").read_text(encoding="utf-8"))
    planned = {row["unit_id"]: row for row in planned_index["rows"]}
    kf_by_shot = {t["shot_id"]: t for t in keyframes["tasks"]}
    monologue_reuse = monologue_reuse_sources(keyframe_manifest_path)
    anchor_path = pre / f"{ep}_VIDEO_UNIT_ANCHOR_PLAN_V1.json"
    anchors = {u["unit_id"]: u for u in (json.loads(anchor_path.read_text(encoding="utf-8")).get("units") or [])} if anchor_path.is_file() else {}
    qa_dir = Path(args.qa_dir)

    rows, aliases, missing_qa, problems = [], {}, [], []
    for unit in grouping["units"]:
        uid = unit["unit_id"]
        shots = unit["editorial_shot_ids"]
        for shot_id in shots:
            if shot_id == shots[0] or shot_id not in kf_by_shot:
                aliases[shot_id] = uid
        first = kf_by_shot.get(shots[0])
        derivation = None
        if not first and shots[0] in monologue_reuse:
            # CAMERA_GRAMMAR_V1 monologue group: this unit continues the same speaker's earlier take
            # after a cutaway and starts from THAT take's keyframe (exact bytes, no paid image).  Its
            # authored still is the reuse source's keyframe prompt -- not the cutaway that happens
            # to precede it (Lycan King E05 2026-11-15: VU-004/007/017 were bound to the listener
            # reaction).  A source that is itself such a reuse is followed to the keyframe it names.
            reuse_row, source, hops = monologue_reuse[shots[0]], "", 0
            while reuse_row and hops < 6:
                source = str(reuse_row.get("reuse_source") or "")
                if source in kf_by_shot:
                    break
                reuse_row = monologue_reuse.get(source)
                hops += 1
            first = kf_by_shot.get(source)
            if first:
                source_unit = next((u["unit_id"] for u in grouping["units"]
                                    if (u.get("editorial_shot_ids") or [None])[0] == source), None)
                derivation = {"kind": MONOLOGUE_REUSE_MODE, "reuse_source_shot_id": source,
                              "reuse_source_unit_id": source_unit or monologue_reuse[shots[0]].get("reuse_source_unit_id"),
                              "keyframe_prompt_of_unit": source_unit or monologue_reuse[shots[0]].get("reuse_source_unit_id")}
        if not first:
            # E02+ anchor policy v4: a unit whose opening anchor is CONTINUITY_DERIVED (materialised
            # from the previous unit's real tail at S6) has no keyframe task of its own.  The nearest
            # authored still is the previous unit's keyframe prompt; the row records the derivation and
            # the digest skips the keyframe-specific checks for it.
            anchor = anchors.get(uid) or {}
            oac = anchor.get("opening_anchor_contract") or {}
            prev = oac.get("previous_unit_id")
            hops = 0
            while prev and not first and hops < 6:
                prev_unit = next((u for u in grouping["units"] if u["unit_id"] == prev), None)
                if not prev_unit:
                    break
                first = kf_by_shot.get(prev_unit["editorial_shot_ids"][0])
                if not first:
                    prev = ((anchors.get(prev) or {}).get("opening_anchor_contract") or {}).get("previous_unit_id")
                hops += 1
            if not first:
                problems.append(f"{uid}: no keyframe task for first shot {shots[0]} and no continuity source")
                continue
            derivation = {"kind": "CONTINUITY_DERIVED_FROM_PREVIOUS_UNIT_TAIL", "source": oac.get("source"),
                          "previous_unit_id": oac.get("previous_unit_id"), "materialized_path": oac.get("materialized_path"),
                          "keyframe_prompt_of_unit": prev}
        kf_path = Path(first["prompt_file"])
        if not kf_path.is_file() or sha(kf_path) != first["prompt_sha256"]:
            problems.append(f"{uid}: keyframe prompt missing or sha mismatch vs keyframe manifest")
            continue
        kf_source_path = kf_path
        if not repair_scope:
            kf_path = archive_external_prompt(kf_path, first["prompt_sha256"], pre)
        vp = planned.get(uid)
        if not vp:
            problems.append(f"{uid}: no planned video prompt")
            continue
        vp_path = Path(vp["path"])
        if not vp_path.is_file() or sha(vp_path) != vp["sha256"]:
            problems.append(f"{uid}: planned video prompt missing or sha mismatch vs planned index")
            continue
        row = {"unit_id": uid,
               "task_key": first.get("task_key"),
               "editorial_shot_ids": shots,
               "keyframe_prompt": {"path": rel(kf_path), "sha256": first["prompt_sha256"], "shot_id": first["shot_id"],
                                   **({"original_source_path": str(kf_source_path)} if kf_path != kf_source_path else {}),
                                   **({"scene_state_projection_ref": first["scene_state_projection_ref"]}
                                      if "scene_state_projection_ref" in first else {}),
                                   **({"derivation": derivation} if derivation else {})},
               "video_prompt": {"path": rel(vp_path), "sha256": vp["sha256"],
                                "scope": "PLANNED_PROMPT_COMPILATION_NOT_MEDIA_ADMISSION"}}
        qa_path = qa_dir / f"{uid}.json"
        if qa_path.is_file():
            row["prompt_qa"] = {"path": rel(qa_path), "sha256": sha(qa_path)}
        else:
            missing_qa.append(uid)
        rows.append(row)
        # A unit whose anchor plan needs a second keyframe (IDENTITY_OR_PROP_REANCHOR) has a second
        # keyframe task whose uid is its own shot_id.  Give it its own scoped row (same planned
        # video prompt, its own keyframe prompt, its own QA receipt) instead of an alias, so the
        # gate binds each paid keyframe prompt to a reviewed text.
        for shot_id in shots[1:]:
            extra = kf_by_shot.get(shot_id)
            if not extra:
                continue
            ep_path = Path(extra["prompt_file"])
            if not ep_path.is_file() or sha(ep_path) != extra["prompt_sha256"]:
                problems.append(f"{uid}/{shot_id}: second keyframe prompt missing or sha mismatch")
                continue
            ep_source_path = ep_path
            if not repair_scope:
                ep_path = archive_external_prompt(ep_path, extra["prompt_sha256"], pre)
            row2 = {"unit_id": shot_id, "parent_unit_id": uid, "row_kind": "SECOND_KEYFRAME_OF_UNIT",
                    "task_key": extra.get("task_key"),
                    "editorial_shot_ids": shots,
                    "keyframe_prompt": {"path": rel(ep_path), "sha256": extra["prompt_sha256"], "shot_id": shot_id,
                                        **({"original_source_path": str(ep_source_path)} if ep_path != ep_source_path else {}),
                                        **({"scene_state_projection_ref": extra["scene_state_projection_ref"]}
                                           if "scene_state_projection_ref" in extra else {})},
                    "video_prompt": dict(row["video_prompt"])}
            qa2 = qa_dir / f"{shot_id}.json"
            if qa2.is_file():
                row2["prompt_qa"] = {"path": rel(qa2), "sha256": sha(qa2)}
            else:
                missing_qa.append(shot_id)
            rows.append(row2)

    manifest_path = pre / (f"{ep}_PROMPT_BATCH_S5_REPAIR_{marker['sha256'][:16]}.json"
                           if repair_scope else f"{ep}_PROMPT_BATCH_V1.json")
    execution_scope = None
    context_rows = None
    if repair_scope:
        from tools.episode_prompt_batch_gate import context_digest
        selected = set(repair_scope["selected_task_keys"])
        context_rows = [{**{k: copy.deepcopy(v) for k, v in row.items() if k != "prompt_qa"},
                         "mode": "CONTEXT_ONLY"} for row in rows]
        rows = [row for row in rows if row.get("task_key") in selected]
        if len(rows) != len(selected) or {row.get("task_key") for row in rows} != selected:
            problems.append("S5_REPAIR_SELECTED_TASKS_NOT_ONE_TO_ONE_WITH_BATCH_ROWS")
        aliases = {sid: row["unit_id"] for row in rows for sid in [row["keyframe_prompt"]["shot_id"]]}
        missing_qa = [row["unit_id"] for row in rows if "prompt_qa" not in row]
        execution_scope = {
            "kind": "S5_EXECUTION_REPAIR", "episode": ep,
            "repair_plan_ref": {"path": str(plan_path), "sha256": marker["sha256"]},
            "contract_ref": {"path": marker["contract_path"], "sha256": sha(Path(marker["contract_path"]))},
            "execution_manifest_ref": {"path": str(keyframe_manifest_path.resolve()), "sha256": sha(keyframe_manifest_path)},
            "grouping_plan_ref": {"path": str((pre / f"{ep}_VIDEO_UNIT_GROUPING_PLAN_V1.json").resolve()),
                                  "sha256": sha(pre / f"{ep}_VIDEO_UNIT_GROUPING_PLAN_V1.json")},
            "planned_index_ref": {"path": str((pre / f"{ep}_GROUPED_SEEDANCE_MANIFEST_PLANNING_V1.planned_prompts.json").resolve()),
                                  "sha256": sha(pre / f"{ep}_GROUPED_SEEDANCE_MANIFEST_PLANNING_V1.planned_prompts.json")},
            "selected_task_keys": repair_scope["selected_task_keys"],
            "context_sha256": context_digest(context_rows),
        }
    if problems:
        # A unit whose prompt cannot be bound is DROPPED from `rows` above.  Writing that set would
        # replace the last good registration with one that silently lacks the unit (E11
        # 2026-10-09: a stale planning-index row turned a 58-row batch into 57 on disk).  Refuse to
        # write; the previous registration stays exactly as it was.  Missing QA receipts are not a
        # problem here: the first registration must be written before receipts can exist.
        report = {"schema": "nalu.prompt_batch_register_report.v1", "episode": ep,
                  "execution_id": args.execution_id, "manifest": str(manifest_path),
                  "manifest_written": False, "rows": len(rows),
                  "units_expected": len(grouping["units"]), "aliases": len(aliases),
                  "missing_qa": missing_qa, "problems": problems, "status": "HOLD",
                  "note": "nothing was written; the previous registration is unchanged"}
        Path(args.report).write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        print(json.dumps({k: report[k] for k in ("status", "rows", "units_expected", "missing_qa",
                                                 "problems", "manifest_written")}, ensure_ascii=False))
        return 2
    manifest = {"schema": "nalu.prompt_batch_manifest.v1", "execution_id": args.execution_id, "episode": ep,
                "generated_at": datetime.now(timezone.utc).isoformat(),
                "generated_by": "prompt_batch_register.v1",
                "grouping_plan_sha256": sha(pre / f"{ep}_VIDEO_UNIT_GROUPING_PLAN_V1.json"),
                "keyframe_manifest_sha256": sha(keyframe_manifest_path),
                "planned_prompts_index_sha256": sha(pre / f"{ep}_GROUPED_SEEDANCE_MANIFEST_PLANNING_V1.planned_prompts.json"),
                "rows": rows}
    if execution_scope:
        manifest.update(execution_scope=execution_scope, context_rows=context_rows)
        from tools.episode_prompt_batch_gate import s5_repair_context_failures
        scope_failures = s5_repair_context_failures(ENGINE, {"episode": ep, "execution_scope": execution_scope}, manifest)
        if scope_failures:
            raise ValueError("S5_REPAIR_REGISTER_CONTEXT_INVALID:" + ",".join(scope_failures))

    # A registration is per-episode runtime state, so it is written under the runtime root, which
    # tools/episode_prompt_batch_gate.py also reads first.  Writing it into the engine clone left a
    # tracked file dirty after every pipeline run, and the line-upgrade preflight flags exactly that.
    # The read and write paths come from one resolver so the two cannot drift apart again.
    os.environ.setdefault("NALU_RUNTIME_ROOT", str(RUNTIME))
    if str(ENGINE) not in sys.path:
        sys.path.insert(0, str(ENGINE))
    from tools.episode_prompt_batch_gate import resolve_policy_path, registration_write_path
    policy_src = ENGINE / "configs/EPISODE_PROMPT_BATCH_POLICY.json"
    policy_dst = registration_write_path(ENGINE)
    seed = resolve_policy_path(ENGINE)
    if not seed.is_file():
        seed = policy_src
    policy = json.loads(seed.read_text(encoding="utf-8"))
    prior_execution = (policy.get("executions") or {}).get(args.execution_id)
    if execution_scope:
        if prior_execution and (prior_execution.get("execution_scope") or {}).get("repair_plan_ref") != execution_scope["repair_plan_ref"]:
            raise ValueError("S5_REPAIR_EXECUTION_ID_ALREADY_USED")
        policy.setdefault("s5_repair_plan_executions", {})[marker["sha256"]] = args.execution_id
    else:
        policy.setdefault("task_key_execution_prefixes", {})[f"{ep}-"] = args.execution_id
    policy.setdefault("executions", {})[args.execution_id] = {
        "required": True,
        "episode": ep,
        "unit_ids": [r["unit_id"] for r in rows],
        "unit_aliases": aliases,
        "manifest_ref": rel(manifest_path),
        "registered_at": datetime.now(timezone.utc).isoformat(),
        "registered_by": "prompt_batch_register.v1 (nalu line)",
        "authorization": (
            "ENGINE_PROMPT_BATCH_POLICY: free preproduction registration only; "
            "does not authorize a provider POST or paid production"
        ),
        "provider_post_authorized": False,
        **({"execution_scope": execution_scope} if execution_scope else {}),
    }
    manifest_path.write_text(json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    policy_dst.parent.mkdir(parents=True, exist_ok=True)
    policy_dst.write_text(json.dumps(policy, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    report = {"schema": "nalu.prompt_batch_register_report.v1", "episode": ep, "execution_id": args.execution_id,
              "manifest": str(manifest_path), "policy": str(policy_dst), "rows": len(rows),
              "units_expected": len(grouping["units"]), "aliases": len(aliases),
              "missing_qa": missing_qa, "problems": problems,
              "status": "PASS" if not problems and not missing_qa and (
                  len(rows) == len(repair_scope["selected_task_keys"]) if repair_scope
                  else len(rows) >= len(grouping["units"])) else "HOLD"}
    if execution_scope:
        report.update(execution_scope=execution_scope, context_rows=len(context_rows),
                      note="Context-only rows are not generation or media admission; prior full-batch registration is unchanged.")
    if rows:
        from tools.episode_prompt_batch_gate import evaluate
        gate_report = evaluate(ENGINE, policy["executions"][args.execution_id],
                               execution_id=args.execution_id, unit_id=rows[0]["unit_id"])
        report["status"] = "PASS" if gate_report["status"] == "PASS" else "HOLD"
        report["gate_failures"] = gate_report["failures"]
    Path(args.report).write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps({k: report[k] for k in ("status", "rows", "units_expected", "missing_qa", "problems")}, ensure_ascii=False))
    return 0 if report["status"] == "PASS" else 2


if __name__ == "__main__":
    sys.exit(main())
