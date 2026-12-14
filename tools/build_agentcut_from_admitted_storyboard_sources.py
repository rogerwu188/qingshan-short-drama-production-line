#!/usr/bin/env python3
"""Build a fresh AgentCut project from admitted storyboard source slots."""

import argparse
import hashlib
import json
from pathlib import Path

try:
    from tools.measured_edit_constraints import load_constraints, resolve_source_interval
    from tools.audio_postproduction_contract import PROFILE_CONFIG, validate_audio_profile
    from tools.audio_profile_binding import apply_audio_profile_binding, validate_audio_profile_binding
    from tools.sound_cue_contract import evaluate as evaluate_sound_cues
    from tools.editorial_pacing_contract import editorial_duration
    from tools import frame_aspect as _frame_aspect
except ModuleNotFoundError:  # Direct execution from tools/.
    from measured_edit_constraints import load_constraints, resolve_source_interval
    from audio_postproduction_contract import PROFILE_CONFIG, validate_audio_profile  # type: ignore
    from audio_profile_binding import apply_audio_profile_binding, validate_audio_profile_binding  # type: ignore
    from sound_cue_contract import evaluate as evaluate_sound_cues  # type: ignore
    from editorial_pacing_contract import editorial_duration  # type: ignore
    import frame_aspect as _frame_aspect  # type: ignore


ROOT = Path(__file__).resolve().parents[1]


def _abs(path):
    value = Path(path)
    return value if value.is_absolute() else ROOT / value


def sha256(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def build(
    episode,
    receipts,
    review_results,
    out_project,
    out_admission,
    output_video,
    expected_slots,
    generation_contract=None,
    measured_edit_constraints=None,
    weak_admission=None,
    dialogue_tail_trim=None,
    dialogue_sound_bridge=None,
    dialogue_head_trim=None,
    push_in_compensation=None,
    unit_recut=None,
    stabilized_clips=None,
    unit_audio_levelling=None,
    audio_cut_crossfade_seconds=None,
    text_removal=None,
    dialogue_jcut=None,
    aspect_ratio=None,
    shot_guard=None,
    face_deshine=None,
):
    # the delivery raster (2026-12-05): a 768p H3 episode keeps H3's native 768x1344 (1344x768 landscape); 480p /
    # SD2 / unknown keep 720x1280 (1280x720 landscape)
    _output_size = _frame_aspect.episode_delivery_size(episode, aspect=aspect_ratio)
    if generation_contract is None:
        raise ValueError("generation_contract is required for automatic audio-profile binding")
    generation_contract_path = _abs(generation_contract)
    generation_contract_payload = json.loads(generation_contract_path.read_text(encoding="utf-8"))
    if generation_contract_payload.get("episode") != episode:
        raise ValueError(
            f"generation contract episode mismatch: {generation_contract_payload.get('episode')} vs {episode}"
        )
    if isinstance(review_results, (str, Path)):
        review_results = [review_results]
    passed_paths = set()
    weak_rows = {}
    if weak_admission:
        try:
            from tools.weak_media_admission import load_admission
        except ModuleNotFoundError:
            from weak_media_admission import load_admission
        weak_rows = load_admission(_abs(weak_admission), episode)
    for review_result in review_results:
        review = json.loads(_abs(review_result).read_text())
        passed_paths.update(str(Path(row["path"]).resolve()) for row in review.get("passed_items", []))
    admitted = {}
    latest_non_silent_audio = {}
    for receipt_path in receipts:
        receipt = json.loads(_abs(receipt_path).read_text())
        for task in receipt.get("tasks", []):
            source_id = task.get("source_id") or task.get("dialogue_id")
            output_path = task.get("output_path")
            if not source_id or not output_path or not _abs(output_path).is_file():
                continue
            metadata = task.get("metadata") or {}
            if weak_admission:
                proof = weak_rows.get(source_id)
                if (not proof or Path(proof['media_path']).resolve() != _abs(output_path).resolve()
                        or proof['media_sha256'] != sha256(_abs(output_path))):
                    raise ValueError(f"weak admission does not bind source: {source_id}")
                passed_paths.add(str(_abs(output_path).resolve()))
            if not metadata.get("silent_visual_replacement"):
                latest_non_silent_audio[source_id] = task
            if task.get("status") == "qa_pass" or str(_abs(output_path).resolve()) in passed_paths:
                admitted[source_id] = task

    if len(admitted) != expected_slots:
        raise ValueError(f"expected {expected_slots} admitted slots, found {len(admitted)}: {sorted(admitted)}")
    missing_review = [source_id for source_id, task in admitted.items() if str(_abs(task["output_path"]).resolve()) not in passed_paths]
    if missing_review:
        raise ValueError(f"admitted sources missing AI-review PASS: {missing_review}")

    edit_constraints = load_constraints(_abs(measured_edit_constraints) if measured_edit_constraints else None)
    if set(edit_constraints) - set(admitted):
        raise ValueError("MEASURED_EDIT_UNKNOWN_SOURCE: " + str(sorted(set(edit_constraints) - set(admitted))))

    # CAMERA_GRAMMAR_V1 dialogue tail trim (S7 report, tools/dialogue_tail_trim.py): unit -> kept source end.
    tail_keep = {}
    if dialogue_tail_trim:
        tail_report = json.loads(_abs(dialogue_tail_trim).read_text(encoding="utf-8"))
        tail_keep = {str(row["unit_id"]): float(row["kept_seconds"])
                     for row in tail_report.get("units") or [] if row.get("trimmed")}

    # CAMERA_GRAMMAR_V1 dialogue head trim (S7 report, tools/dialogue_head_trim.py): unit -> new source in-point
    # (extra speech before the scripted line is cut; picture and sound move together).
    head_cut = {}
    if dialogue_head_trim:
        head_report = json.loads(_abs(dialogue_head_trim).read_text(encoding="utf-8"))
        head_cut = {str(row["unit_id"]): float(row["head_cut_seconds"])
                    for row in head_report.get("units") or [] if row.get("trimmed")}

    # S7 J-cut (tools/dialogue_jcut.py, device 1101 E27 2026-11-25): next-unit in-points already moved inside the
    # head-trim report; here each one is checked against the clip actually built and its audio pre-roll registered
    # (metadata.audio_jcut, rendered by render_portable_timeline).  A J-cut that cannot be honoured gets its in-point
    # back, so no syllable of the next line is ever lost.
    jcut_rows = {}
    jcut_report_path = None
    if dialogue_jcut:
        jcut_report_path = _abs(dialogue_jcut)
        jcut_rows = {str(r["to_unit_id"]): r
                     for r in json.loads(jcut_report_path.read_text(encoding="utf-8")).get("rows") or []
                     if r.get("status") == "APPLIED"}
    jcuts = []
    jcut_reverted = []

    # CAMERA_GRAMMAR_V1 push-in compensation (S7 report, tools/push_in_compensation.py): unit -> compensated clip
    # (same frames, audio stream copied bit-exact).  Used for the unit's picture AND native sound, so both clips keep
    # one source; a row whose source or output sha no longer matches is ignored (the original clip is used).
    push_in = {}
    if push_in_compensation:
        try:
            from tools.push_in_compensation import applied_sources as _push_in_applied
        except ModuleNotFoundError:
            from push_in_compensation import applied_sources as _push_in_applied  # type: ignore
        push_in = _push_in_applied(json.loads(_abs(push_in_compensation).read_text(encoding="utf-8")))

    # Lock-off / smoothing stabilisation (S7 summary, lines/nalu/runtime/tools/clip_lockoff_stabilize.py; Roger
    # 2026-10-30 E12 item 2): unit -> derived clip whose camera path was locked or smoothed, audio copied bit-exact.
    # Same contract as push-in compensation (one derived file for picture and sound); a re-cut unit wins over it
    # because the re-cut already read the stabilised frames through its overlay dir.
    stabilized = {}
    if stabilized_clips:
        try:
            from clip_lockoff_stabilize import applied_sources as _stab_applied  # lines/nalu/runtime/tools on sys.path
        except ModuleNotFoundError:
            import importlib.util as _ilu
            _spec = _ilu.spec_from_file_location(
                "clip_lockoff_stabilize", Path(__file__).resolve().parents[1] / "lines/nalu/runtime/tools/clip_lockoff_stabilize.py")
            _mod = _ilu.module_from_spec(_spec); _spec.loader.exec_module(_mod)  # type: ignore[union-attr]
            _stab_applied = _mod.applied_sources
        stabilized = _stab_applied(json.loads(_abs(stabilized_clips).read_text(encoding="utf-8")))

    # Editorial unit re-cut (S7 report, lines/nalu/runtime/tools/unit_recut.py; Roger 2026-10-30 E12 item 3): unit ->
    # derived clip rendered from an authored segment list (dropped babble, reaction cutaways, picture swaps with the
    # unit's own voice kept).  Picture AND sound come from the derived file with in=0 and the report's duration; the
    # editor's cut list overrides the measured-edit / head / tail trims for that unit.  A row whose source or output
    # sha no longer matches is ignored (the original clip and its measured interval are used).
    recut = {}
    if unit_recut:
        try:
            from unit_recut import applied_sources as _recut_applied  # lines/nalu/runtime/tools on sys.path
        except ModuleNotFoundError:
            import importlib.util as _ilu
            _spec = _ilu.spec_from_file_location(
                "unit_recut", Path(__file__).resolve().parents[1] / "lines/nalu/runtime/tools/unit_recut.py")
            _mod = _ilu.module_from_spec(_spec); _spec.loader.exec_module(_mod)  # type: ignore[union-attr]
            _recut_applied = _mod.applied_sources
        recut = _recut_applied(json.loads(_abs(unit_recut).read_text(encoding="utf-8")))

    # CAMERA_GRAMMAR_V1 per-unit audio levelling (S7 report, tools/s7_audio_smoothing.py): unit -> remux of the unit's
    # picture (video stream copied) with its own native audio levelled (static gain + limiter, same in/out).
    levelled = {}
    if unit_audio_levelling:
        try:
            from tools.s7_audio_smoothing import applied_sources as _levelled_applied
        except ImportError:
            from s7_audio_smoothing import applied_sources as _levelled_applied  # type: ignore
        levelled = _levelled_applied(json.loads(_abs(unit_audio_levelling).read_text(encoding="utf-8")))

    # Local burned-text removal (S7 report, tools/burned_text_removal.py; line owner 2026-11-23, last resort after
    # every paid redo): unit -> cleaned copy of the clip this builder would use for the unit's picture (same frames,
    # fps and audio stream).  Applied LAST, only when the row's source is exactly that picture file (path + sha on
    # disk) and the cleaned file still has its recorded sha; anything else keeps the picture as it was.
    text_removed = {}
    if text_removal:
        try:
            from tools.burned_text_removal import applied_sources as _removal_applied
        except ModuleNotFoundError:
            from burned_text_removal import applied_sources as _removal_applied  # type: ignore
        text_removed = _removal_applied(json.loads(_abs(text_removal).read_text(encoding="utf-8")))

    # Free face de-shine (S7 report, tools/face_deshine.py; owner 2026-12-14, 焚骨宴 E12): unit -> de-shined copy of the
    # picture this builder would use (same frames, audio stream copied).  Applied LAST, after the text removal, only
    # when the row's source is exactly that picture file (path + sha on disk) and the output still has its sha.
    deshined = {}
    if face_deshine:
        try:
            from tools.face_deshine import applied_sources as _deshine_applied
        except ModuleNotFoundError:
            from face_deshine import applied_sources as _deshine_applied  # type: ignore
        deshined = _deshine_applied(json.loads(_abs(face_deshine).read_text(encoding="utf-8")))

    video_clips = []
    audio_clips = []
    admissions = []
    original_sources = {}
    cursor = 0.0
    for source_id, task in sorted(admitted.items()):
        source = _abs(task["output_path"])
        original_sources[source_id] = source
        duration = float(task.get("duration") or 4.0)
        metadata = task.get("metadata") or {}
        dialogue_lines = metadata.get("selected_dialogue") or []
        expected_text = "".join(str(row.get("text") or "") for row in dialogue_lines)
        silent = bool(metadata.get("silent_visual_replacement"))
        audio_task = latest_non_silent_audio.get(source_id) if silent else task
        if not audio_task or not _abs(audio_task["output_path"]).is_file():
            raise ValueError(f"missing admitted dialogue audio source for {source_id}")
        audio_source = _abs(audio_task["output_path"])
        source_in = 0.0
        measured_edit = None
        recut_row = recut.get(source_id)
        recut_meta = None
        if recut_row is not None and audio_source.resolve() == source.resolve() \
                and str(Path(str(recut_row.get("source"))).resolve()) == str(source.resolve()) \
                and recut_row.get("source_sha256") == sha256(source):
            derived = _abs(recut_row["output"])
            recut_meta = {"original_source": str(source), "original_sha256": recut_row["source_sha256"],
                          "derived_source": str(derived), "derived_sha256": recut_row["output_sha256"],
                          "segments": recut_row.get("segments"), "internal_cuts_s": recut_row.get("internal_cuts_s"),
                          "frames_borrowed_from": recut_row.get("frames_borrowed_from"),
                          "overrides": ["measured_edit", "dialogue_head_trim", "dialogue_tail_trim", "editorial_keep"],
                          "report": str(_abs(unit_recut))}
            duration = float(recut_row["duration"])
            source_in = 0.0
        if source_id in edit_constraints and recut_meta is None:
            if audio_source.resolve() != source.resolve():
                raise ValueError("MEASURED_EDIT_REQUIRES_SAME_NATIVE_AV_SOURCE")
            source_in, duration, measured_edit = resolve_source_interval(
                edit_constraints[source_id], source, duration)
        # Whole-scene cut margin (editorial_keep_seconds).  The provider slot is a
        # ceiling, not a required length: when the admitted task declares a
        # keep target, the clip ends there instead of holding the full slot.
        # A dialogue-bearing task may shorten only with a verified speech end;
        # a duration target alone is never evidence of where speech ends.
        editorial_keep = float(metadata.get("editorial_keep_seconds") or 0) or None
        if recut_meta is not None:
            editorial_keep = None
        if editorial_keep is not None:
            verified_end = metadata.get("verified_speech_end_seconds")
            kept = editorial_duration(
                {"duration_seconds": duration, "editorial_keep_seconds": editorial_keep},
                duration,
                contains_dialogue=bool(dialogue_lines),
                verified_end=float(verified_end) if verified_end is not None else None,
            )
            if abs(kept - duration) > 1e-6:
                clip_metadata_editorial = {
                    "requested_keep_seconds": editorial_keep,
                    "applied_keep_seconds": kept,
                    "provider_slot_seconds": duration,
                    "verified_speech_end_seconds": float(verified_end) if verified_end is not None else None,
                }
                duration = kept
            else:
                clip_metadata_editorial = None
        else:
            clip_metadata_editorial = None
        tail_trim = None
        if recut_meta is None and source_id in tail_keep and 0 < tail_keep[source_id] - source_in < duration:
            tail_trim = {"provider_slot_seconds": duration,
                         "kept_seconds": round(tail_keep[source_id] - source_in, 6),
                         "report": str(_abs(dialogue_tail_trim))}
            duration = tail_trim["kept_seconds"]
        head_trim = None
        if recut_meta is None and source_id in head_cut and source_in == 0.0 and 0 < head_cut[source_id] < duration:
            head_trim = {"head_cut_seconds": round(head_cut[source_id], 6),
                         "kept_seconds": round(duration - head_cut[source_id], 6),
                         "report": str(_abs(dialogue_head_trim))}
            source_in = head_trim["head_cut_seconds"]
            duration = head_trim["kept_seconds"]
        jcut_row = jcut_rows.get(source_id)
        jcut_meta = None
        if jcut_row is not None:
            prev_meta = (video_clips[-1].get("metadata") or {}) if video_clips else {}
            honoured = (head_trim is not None
                        and abs(float(head_trim["head_cut_seconds"]) - float(jcut_row["after_in"])) <= 0.002
                        and prev_meta.get("source_id") == str(jcut_row.get("from_unit_id"))
                        and not prev_meta.get("unit_recut") and not prev_meta.get("sound_bridge_out")
                        and float(jcut_row["preroll"]) <= source_in + 1e-6)
            if honoured:
                jcut_meta = {"from_unit_id": jcut_row["from_unit_id"], "preroll_seconds": float(jcut_row["preroll"]),
                             "overlap_seconds": float(jcut_row["overlap"]),
                             "fade_in_seconds": float(jcut_row.get("fade_in") or 0.03),
                             "fade_out_seconds": float(jcut_row.get("fade_out") or 0.03),
                             "in_point_before_jcut": float(jcut_row["before_in"]),
                             "report": str(jcut_report_path)}
            elif head_trim is not None and abs(float(head_trim["head_cut_seconds"]) - float(jcut_row["after_in"])) <= 0.002:
                # the head trim carries the J-cut in-point but its pre-roll cannot be played: restore the in-point
                back = max(0.0, float(jcut_row["before_in"]))
                duration = round(duration + (source_in - back), 6)
                source_in = back
                head_trim = {**head_trim, "head_cut_seconds": round(back, 6), "kept_seconds": round(duration, 6),
                             "jcut_reverted": True}
                jcut_reverted.append(source_id)
        stab_row = stabilized.get(source_id) if recut_meta is None else None
        stab_meta = None
        if stab_row is not None and audio_source.resolve() == source.resolve() \
                and str(Path(str(stab_row.get("source"))).resolve()) == str(source.resolve()) \
                and stab_row.get("source_sha256") == sha256(source):
            stab_meta = {"original_source": str(source), "original_sha256": stab_row["source_sha256"],
                         "stabilized_source": str(_abs(stab_row["output"])), "stabilized_sha256": stab_row["output_sha256"],
                         "mode": stab_row.get("mode"), "crop_applied": stab_row.get("crop_applied"),
                         "before": {k: (stab_row.get("before") or {}).get(k) for k in ("camera_class", "reversals_per_s")},
                         "after": {k: (stab_row.get("after") or {}).get(k) for k in ("camera_class", "reversals_per_s")},
                         "report": str(_abs(stabilized_clips))}
        push_row = push_in.get(source_id) if (recut_meta is None and stab_meta is None) else None   # one derived clip per unit
        push_in_meta = None
        if push_row is not None and str(Path(str(push_row.get("source"))).resolve()) == str(source.resolve()) \
                and push_row.get("source_sha256") == sha256(source):
            compensated = _abs(push_row["output"])
            push_in_meta = {"original_source": str(source), "original_sha256": push_row["source_sha256"],
                            "compensated_source": str(compensated), "compensated_sha256": push_row["output_sha256"],
                            "max_crop": push_row.get("max_crop"), "cap_hit": push_row.get("cap_hit"),
                            "report": str(_abs(push_in_compensation))}
        audio_metadata = audio_task.get("metadata") or {}
        audio_dialogue_lines = audio_metadata.get("selected_dialogue") or []
        audio_expected_text = "".join(str(row.get("text") or "") for row in audio_dialogue_lines)
        if silent and audio_expected_text.strip():
            raise ValueError(
                f"speaking silent-visual replacement for {source_id} cannot reuse dialogue audio "
                "from another multimodal candidate"
            )
        clip_metadata = {
            "episode": episode,
            "source_id": source_id,
            "multimodal_task_id": task.get("task_id"),
            "beat_id": metadata.get("beat_id"),
            "source_qa": "ALLOW_WEAK_POSTCHECK_NOT_FULL_VISUAL_PASS" if weak_admission else "PASS_OBJECTIVE_AND_AI_REVIEW",
            "visual_replacement_only": silent,
            "audio_source_preserved": silent,
            "source_review_batches": [str(_abs(path)) for path in review_results],
        }
        if weak_admission:
            clip_metadata['policy_admission'] = weak_rows[source_id]
            clip_metadata['policy_admission_path'] = str(_abs(weak_admission))
            clip_metadata['policy_admission_sha256'] = sha256(_abs(weak_admission))
        if measured_edit is not None:
            measured_edit["applied_to_project"] = True
            clip_metadata["measured_edit"] = measured_edit
        if clip_metadata_editorial is not None:
            clip_metadata["editorial_keep"] = clip_metadata_editorial
        if tail_trim is not None:
            clip_metadata["dialogue_tail_trim"] = tail_trim
        if head_trim is not None:
            clip_metadata["dialogue_head_trim"] = head_trim
        if jcut_meta is not None:
            clip_metadata["dialogue_jcut"] = jcut_meta
            jcuts.append({"index": len(video_clips), "to_unit_id": source_id, **jcut_meta})
        if push_in_meta is not None:
            clip_metadata["push_in_compensation"] = push_in_meta
        if recut_meta is not None:
            clip_metadata["unit_recut"] = recut_meta
        if stab_meta is not None:
            clip_metadata["clip_stabilization"] = stab_meta
        picture_source = (recut_meta["derived_source"] if recut_meta
                          else stab_meta["stabilized_source"] if stab_meta
                          else push_in_meta["compensated_source"] if push_in_meta else str(source))
        # CAMERA_GRAMMAR_V1 unit audio levelling: a remux of this unit's picture (video stream copied bit-exact) with
        # its own native audio levelled; picture and sound keep one source (speaking-unit audio contract)
        level_row = levelled.get(source_id) if (recut_meta is None and stab_meta is None) else None
        level_meta = None
        if level_row is not None and audio_source.resolve() == source.resolve() \
                and str(Path(str(level_row.get("source"))).resolve()) == str(source.resolve()) \
                and level_row.get("source_sha256") == sha256(source) \
                and str(Path(str(level_row.get("picture_source"))).resolve()) == str(Path(picture_source).resolve()) \
                and level_row.get("picture_sha256") == sha256(Path(picture_source)):
            level_meta = {"original_source": str(source), "picture_source": picture_source,
                          "levelled_source": str(_abs(level_row["output"])),
                          "levelled_sha256": level_row["output_sha256"], "gain_db": level_row.get("gain_db"),
                          "role": level_row.get("role"), "report": str(_abs(unit_audio_levelling))}
            clip_metadata["unit_audio_levelling"] = level_meta
            picture_source = level_meta["levelled_source"]
        removal_row = text_removed.get(source_id)
        removal_meta = None
        if removal_row is not None \
                and str(Path(str(removal_row.get("source"))).resolve()) == str(Path(picture_source).resolve()) \
                and removal_row.get("source_sha256") == sha256(Path(picture_source)) \
                and _abs(removal_row["output"]).is_file() \
                and removal_row.get("output_sha256") == sha256(_abs(removal_row["output"])):
            removal_meta = {"picture_source": picture_source, "picture_sha256": removal_row["source_sha256"],
                            "cleaned_source": str(_abs(removal_row["output"])),
                            "cleaned_sha256": removal_row["output_sha256"],
                            "stage": removal_row.get("stage"), "strict_verdict": removal_row.get("strict_verdict"),
                            "report": str(_abs(text_removal))}
            clip_metadata["burned_text_removal"] = removal_meta
        final_picture = removal_meta["cleaned_source"] if removal_meta else picture_source
        deshine_row = deshined.get(source_id)
        deshine_meta = None
        if deshine_row is not None \
                and str(Path(str(deshine_row.get("source"))).resolve()) == str(Path(final_picture).resolve()) \
                and deshine_row.get("source_sha256") == sha256(Path(final_picture)) \
                and _abs(deshine_row["output"]).is_file() \
                and deshine_row.get("output_sha256") == sha256(_abs(deshine_row["output"])):
            deshine_meta = {"picture_source": final_picture, "picture_sha256": deshine_row["source_sha256"],
                            "deshined_source": str(_abs(deshine_row["output"])),
                            "deshined_sha256": deshine_row["output_sha256"],
                            "strength": deshine_row.get("strength"), "algo_version": deshine_row.get("algo_version"),
                            "metrics": deshine_row.get("metrics"), "report": str(_abs(face_deshine))}
            clip_metadata["face_deshine"] = deshine_meta
        video_clips.append({
            "id": f"{episode}-{source_id}-VIDEO",
            "source": deshine_meta["deshined_source"] if deshine_meta else final_picture,
            "start": round(cursor, 6),
            "in": source_in,
            "duration": duration,
            "metadata": clip_metadata,
        })
        audio_clip_source = (recut_meta["derived_source"] if recut_meta
                             else stab_meta["stabilized_source"] if stab_meta
                             else push_in_meta["compensated_source"]
                             if push_in_meta and audio_source.resolve() == source.resolve() else str(audio_source))
        if level_meta is not None:
            audio_clip_source = level_meta["levelled_source"]
        if removal_meta is not None and str(Path(audio_clip_source).resolve()) == str(Path(picture_source).resolve()):
            # the cleaned clip carries the picture file's audio stream copied: picture and sound keep one source
            audio_clip_source = removal_meta["cleaned_source"]
        if deshine_meta is not None and str(Path(audio_clip_source).resolve()) == str(Path(final_picture).resolve()):
            # the de-shined clip carries the picture file's audio stream copied: picture and sound keep one source
            audio_clip_source = deshine_meta["deshined_source"]
        audio_clips.append({
            "id": f"{episode}-{source_id}-AUDIO",
            # the compensated clip carries the same audio stream (copied); one source for picture and sound
            "source": audio_clip_source,
            "start": round(cursor, 6),
            "in": source_in,
            "duration": duration,
            "volume": 0.78,
            "metadata": {
                "source_id": source_id,
                "multimodal_task_id": audio_task.get("task_id"),
                "beat_id": metadata.get("beat_id"),
                "dialogue_lines": dialogue_lines,
                "expected_text": expected_text,
                "audio_origin": "NATIVE_MULTIMODAL_SOURCE",
                "dialogue_classification": "SPEAKING" if expected_text.strip() else "NON_SPEAKING",
                "reused_for_silent_visual": silent,
                **({"unit_audio_levelling": level_meta} if level_meta is not None else {}),
                **({"dialogue_jcut": jcut_meta} if jcut_meta is not None else {}),
            },
        })
        admissions.append({
            "source_id": source_id,
            "video_path": str(source),
            "video_sha256": task.get("sha256") or sha256(source),
            "audio_path": str(audio_source),
            "audio_sha256": audio_task.get("sha256") or sha256(audio_source),
            "silent_visual_replacement": silent,
            "status": "PASS",
            **({"measured_edit": measured_edit} if measured_edit is not None else {}),
            **({"push_in_compensation": push_in_meta} if push_in_meta is not None else {}),
            **({"unit_recut": recut_meta} if recut_meta is not None else {}),
            **({"clip_stabilization": stab_meta} if stab_meta is not None else {}),
            **({"burned_text_removal": removal_meta} if removal_meta is not None else {}),
            **({"face_deshine": deshine_meta} if deshine_meta is not None else {}),
        })
        cursor += duration

    # S7 shot guard (tools/s7_shot_guard.py, 焚骨宴 E03 2026-12-05: a 0.5 s fragment, the bowl cut away mid-motion):
    # whatever trimmed a clip, a sub-minimum shot is extended or dropped and a cut placed mid-motion moves to where
    # the motion settles.  Evidence rows bind the clip's original source (path + sha); the L-cut owns its speaker's
    # out-point.  Never raises a gate: anything it cannot fix is recorded and the cut stays as built.
    shot_guard_report = None
    if shot_guard:
        try:
            from tools import s7_shot_guard as _guard
        except ModuleNotFoundError:
            import s7_shot_guard as _guard  # type: ignore
        guard_evidence = json.loads(_abs(shot_guard).read_text(encoding="utf-8"))
        guard_bound = {uid for uid, row in (guard_evidence.get("units") or {}).items()
                       if uid in original_sources
                       and str(Path(str(row.get("source"))).resolve()) == str(original_sources[uid].resolve())
                       and row.get("sha256") == sha256(original_sources[uid])}
        guard_skip_out = set()
        if dialogue_sound_bridge:
            guard_skip_out = {str(row.get("from_unit_id")) for row in json.loads(
                _abs(dialogue_sound_bridge).read_text(encoding="utf-8")).get("rows") or []
                if row.get("status") == "REQUESTED"}
        shot_guard_report = _guard.apply(video_clips, audio_clips, guard_evidence, bound_units=guard_bound,
                                         skip_out_units=guard_skip_out)
        shot_guard_report["evidence"] = str(_abs(shot_guard))
        cursor = sum(float(clip["duration"]) for clip in video_clips)

    # CAMERA_GRAMMAR_V1 dialogue sound bridge / L-cut (S7 report, tools/dialogue_sound_bridge.py): the
    # speaker clip ends early, its audio is mixed back over the reaction picture after the render.
    bridges = None
    if dialogue_sound_bridge:
        try:
            from tools import dialogue_sound_bridge as _bridge
        except ModuleNotFoundError:
            import dialogue_sound_bridge as _bridge  # type: ignore
        bridge_report = json.loads(_abs(dialogue_sound_bridge).read_text(encoding="utf-8"))
        if recut:
            # a re-cut unit is a derived clip with its own internal timing: bridges measured on the original
            # clip (speech end / reaction start) no longer apply to it, on either side of the join
            bridge_report = dict(bridge_report, rows=[
                row for row in (bridge_report.get("rows") or [])
                if str(row.get("from_unit_id")) not in recut and str(row.get("to_unit_id")) not in recut])
        bridges = _bridge.apply(video_clips, audio_clips, bridge_report)
        cursor = sum(float(clip["duration"]) for clip in video_clips)

    project_path = _abs(out_project)
    admission_path = _abs(out_admission)
    output_path = _abs(output_video)
    project_path.parent.mkdir(parents=True, exist_ok=True)
    admission_path.parent.mkdir(parents=True, exist_ok=True)
    output_path.parent.mkdir(parents=True, exist_ok=True)
    project = {
        "version": "1.0",
        "metadata": {
            "episode": episode,
            "status": "STANDARD_STORYBOARD_AGENTCUT_NOT_FINAL",
            "source_review_batches": [str(_abs(path)) for path in review_results],
            "sound_design_contract": {
                "required_layers": ["DIALOGUE", "FOLEY", "AMBIENCE", "SFX"],
                "source_track_ids": [f"{episode}_NATIVE_AUDIO"],
            },
            "no_padding": True,
            "runtime_seconds": round(cursor, 6),
            "change_scope": "Assemble all admitted storyboard slots; silent visual repairs reuse the latest non-silent source audio for the same slot.",
        },
        "output": {
            "path": str(output_path),
            # 720x1280; 1280x720 for a landscape episode (owner 2026-12-02; aspect fixed per series by the episode
            # lock -- preproduction/<EP>/video_model.json -- unless the caller passes it); a 768p H3 episode keeps
            # H3's native 768x1344 / 1344x768 (frame_aspect.delivery_size, 2026-12-05)
            "width": _output_size[0],
            "height": _output_size[1],
            "fps": 24,
            "videoCodec": "libx264",
            "audioCodec": "aac",
            "audioBitrate": "192k",
            "audioSampleRate": 48000,
            "pixelFormat": "yuv420p",
            "threads": 4,
        },
        "masterAudioPolicy": {
            "required": True,
            "limiter": True,
            "truePeakCeilingDbtp": -1.0,
            "codecHeadroomDb": 3.0,
            "loudnessTargetLufs": -16,
            "loudnessRangeLu": 11,
            "maxClippedSamples": 0,
            "sampleRateHz": 48000,
        },
        "timeline": {
            "videoTracks": [{"id": f"{episode}_STANDARD_STORYBOARD_VIDEO", "clips": video_clips}],
            "audioTracks": [{"id": f"{episode}_NATIVE_AUDIO", "clips": audio_clips}],
            "subtitleTracks": [],
        },
    }
    if audio_cut_crossfade_seconds:
        # CAMERA_GRAMMAR_V1: render_portable_timeline crossfades the native audio at every cut (not the picture)
        project["metadata"]["audio_cut_crossfade"] = {"seconds": float(audio_cut_crossfade_seconds), "curve": "qsin",
                                                      "policy": "CAMERA_GRAMMAR_V1_EQUAL_POWER_CUT_CROSSFADE"}
    if jcuts or jcut_reverted:
        # S7 J-cut: render_portable_timeline plays each listed clip's audio pre-roll under the previous clip's tail
        project["metadata"]["audio_jcut"] = {"policy": "S7_DIALOGUE_JCUT", "report": str(jcut_report_path),
                                             "cuts": jcuts, "reverted_units": jcut_reverted}
    if shot_guard_report is not None:
        project["metadata"]["shot_guard"] = shot_guard_report
    if bridges is not None:
        project["metadata"]["dialogue_sound_bridge"] = {"report": str(_abs(dialogue_sound_bridge)),
                                                        "bridges": bridges}
    binding = apply_audio_profile_binding(
        project,
        generation_contract_payload,
        contract_path=generation_contract_path,
    )
    binding_failures = validate_audio_profile_binding(project)
    if binding_failures:
        raise ValueError(f"audio profile automatic binding failed: {binding_failures}")
    profile_failures = validate_audio_profile(project)
    if profile_failures:
        raise ValueError(f"audio profile contract failed: {profile_failures}")
    sound_report = evaluate_sound_cues(project, root=ROOT)
    if sound_report["status"] != "PASS":
        raise ValueError(f"sound cue contract failed: {sound_report['failures']}")
    project_path.write_text(json.dumps(project, ensure_ascii=False, indent=2) + "\n")
    admission_path.write_text(json.dumps({
        "schema": "qingshan.standard_storyboard_agentcut_admission.v1",
        "episode": episode,
        "status": "PASS",
        "review_results": [str(_abs(path)) for path in review_results],
        **({"weak_admission": str(_abs(weak_admission)),
            "weak_admission_sha256": sha256(_abs(weak_admission))} if weak_admission else {}),
        "project": str(project_path),
        "output": str(output_path),
        "runtime_seconds": round(cursor, 6),
        "audio_profile_binding": binding,
        "sources": admissions,
    }, ensure_ascii=False, indent=2) + "\n")
    return {"status": "PASS", "episode": episode, "slots": len(admissions), "runtime_seconds": round(cursor, 6), "project": str(project_path)}


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--episode", required=True)
    parser.add_argument("--receipt", action="append", required=True)
    parser.add_argument("--review-result", action="append", default=[])
    parser.add_argument("--weak-admission", help="Explicit hash-bound weak policy admission; does not fabricate AI review PASS")
    parser.add_argument("--out-project", required=True)
    parser.add_argument("--out-admission", required=True)
    parser.add_argument("--output-video", required=True)
    parser.add_argument("--expected-slots", type=int, required=True)
    parser.add_argument("--generation-contract", required=True)
    parser.add_argument("--measured-edit-constraints", help="Optional SHA-bound observed-dialogue source intervals; explicitly rebases following clips")
    parser.add_argument("--dialogue-tail-trim", help="Optional S7 dialogue tail-trim report (CAMERA_GRAMMAR_V1): cut each trimmed unit at its kept_seconds")
    parser.add_argument("--dialogue-head-trim", help="Optional S7 dialogue head-trim report (CAMERA_GRAMMAR_V1): start each trimmed unit at its head_cut_seconds")
    parser.add_argument("--dialogue-sound-bridge", help="Optional S7 dialogue sound-bridge report (CAMERA_GRAMMAR_V1): L-cut the speaker picture before a silent reaction unit")
    parser.add_argument("--unit-audio-levelling", help="Optional S7 per-unit audio levelling report (CAMERA_GRAMMAR_V1): use each unit's levelled remux (video stream copied, native audio levelled) for its picture and sound")
    parser.add_argument("--audio-cut-crossfade-seconds", type=float, help="Optional (CAMERA_GRAMMAR_V1): equal-power native-audio crossfade at every cut, rendered by render_portable_timeline")
    parser.add_argument("--push-in-compensation", help="Optional S7 push-in compensation report (CAMERA_GRAMMAR_V1): use each compensated locked-camera clip (picture + its copied native audio)")
    parser.add_argument("--stabilized-clips", help="Optional S7 lock-off/smoothing summary (clip_lockoff_stabilize.py --summary, Roger 2026-10-30 E12 item 2): use each LOCK_OFF/SMOOTH derived clip for the unit's picture and its bit-exact copied sound")
    parser.add_argument("--unit-recut", help="Optional S7 unit re-cut report (nalu.unit_recut_report.v1, Roger 2026-10-30 E12 item 3): use each APPLIED derived clip for the unit's picture and sound (in=0, report duration), overriding measured-edit / head / tail trims")
    parser.add_argument("--dialogue-jcut", help="Optional S7 J-cut report (tools/dialogue_jcut.py): register each APPLIED J-cut's audio pre-roll (metadata.audio_jcut) when the head-trim in-point matches; otherwise restore the in-point")
    parser.add_argument("--aspect-ratio", choices=("9:16", "16:9"), default=None,
                        help="Output frame aspect (default: the episode's recorded aspect, 9:16 when none)")
    parser.add_argument("--shot-guard", help="Optional S7 shot-guard evidence (tools/s7_shot_guard.py, 焚骨宴 E03 2026-12-05): extend or drop sub-minimum shot fragments and move cuts placed mid-motion to where the motion settles; dialogue never moves")
    parser.add_argument("--text-removal", help="Optional S7 burned-text removal report (tools/burned_text_removal.py, line owner 2026-11-23): use each APPLIED cleaned copy of the unit's picture (same frames and audio) when its source path + sha match the picture this builder chose")
    parser.add_argument("--face-deshine", help="Optional S7 face de-shine report (tools/face_deshine.py, owner 2026-12-14): use each APPLIED de-shined copy of the unit's picture (same frames, audio copied) when its source path + sha match the final picture this builder chose")
    args = parser.parse_args()
    print(json.dumps(build(
        args.episode,
        args.receipt,
        args.review_result,
        args.out_project,
        args.out_admission,
        args.output_video,
        args.expected_slots,
        args.generation_contract,
        args.measured_edit_constraints,
        args.weak_admission,
        args.dialogue_tail_trim,
        args.dialogue_sound_bridge,
        dialogue_head_trim=args.dialogue_head_trim,
        push_in_compensation=args.push_in_compensation,
        unit_recut=args.unit_recut,
        stabilized_clips=args.stabilized_clips,
        unit_audio_levelling=args.unit_audio_levelling,
        audio_cut_crossfade_seconds=args.audio_cut_crossfade_seconds,
        text_removal=args.text_removal,
        aspect_ratio=args.aspect_ratio,
        dialogue_jcut=args.dialogue_jcut,
        shot_guard=args.shot_guard,
        face_deshine=args.face_deshine,
    ), ensure_ascii=False))


if __name__ == "__main__":
    main()
