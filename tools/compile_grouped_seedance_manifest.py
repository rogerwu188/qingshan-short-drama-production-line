#!/usr/bin/env python3
"""Compile editorial Seedance rows into scene-local grouped video-unit preflight rows."""

from __future__ import annotations

import argparse
from copy import deepcopy
import hashlib
import os
import json
import math
from pathlib import Path
from typing import Any

try:
    from tools.video_prompt_action_density_gate import validate_action_timeline
    from tools.grouped_camera_contract import (
        camera_signature,
        compile_camera_prompt,
        validate_camera_plan,
        validate_camera_sequence,
    )
    from tools.grouped_performance_contract import (
        compile_performance_clause,
        compile_visual_sound_clause,
        validate_grouped_beat_contract,
    )
    from tools.grouped_transition_contract import (
        compile_transition_prompt,
        validate_transition_sequence,
    )
    from tools.grouped_anchor_semantic_contract import validate_start_anchor_semantics
    from tools.grouped_internal_continuity_contract import (
        compile_internal_transition_prompt,
        validate_internal_transition_sequence,
    )
    from tools.dialogue_cut_safety import compile_dialogue_windows
    from tools.speaker_voice_contract import (
        attach_speaker_voice_contract,
        speaker_voice_prompt_block,
        task_voice_transport,
        validate_speaker_voice_contract,
    )
    from tools.wardrobe_identity_contract import (
        validate_wardrobe_contract,
        wardrobe_prompt_block,
        wardrobe_rows_for_cast,
    )
    from tools.pose_transition_anchor_gate import evaluate as evaluate_pose_anchors
    from tools.minimax_h3_prompt_compiler import (
        compile_h3_prompt,
        validate_h3_prompt,
        validate_h3_transition_prompt_binding,
    )
    from tools.video_physical_continuity_contract import (
        combat_prompt_block,
        enrich_unit_contract,
        interaction_topology_prompt_block,
        validate_physical_prompt_binding,
    )
    from tools.role_semantic_prompt_gate import role_semantic_compact_prompt_block
    from tools.sd2_background_ecology_contract import (
        build_background_ecology_contract,
        build_weather_visibility_contract,
        compile_background_ecology_prompt_block,
        compile_weather_visibility_prompt_block,
        validate_sd2_ecology_and_weather,
    )
    from tools.sd2_required_prompt_field_gate import validate_required_sd2_field_coverage
    from tools.audio_profile_binding import compile_audio_profile_binding
    from tools.provider_scope_projection import build_provider_scope_projection
except ModuleNotFoundError:  # Direct CLI execution from tools/.
    from video_prompt_action_density_gate import validate_action_timeline
    from grouped_camera_contract import (
        camera_signature,
        compile_camera_prompt,
        validate_camera_plan,
        validate_camera_sequence,
    )
    from grouped_performance_contract import (
        compile_performance_clause,
        compile_visual_sound_clause,
        validate_grouped_beat_contract,
    )
    from grouped_transition_contract import compile_transition_prompt, validate_transition_sequence
    from grouped_anchor_semantic_contract import validate_start_anchor_semantics
    from grouped_internal_continuity_contract import (
        compile_internal_transition_prompt,
        validate_internal_transition_sequence,
    )
    from dialogue_cut_safety import compile_dialogue_windows, minimum_dialogue_safe_integer_duration
    from speaker_voice_contract import (
        attach_speaker_voice_contract,
        speaker_voice_prompt_block,
        task_voice_transport,
        validate_speaker_voice_contract,
    )
    from wardrobe_identity_contract import (
        validate_wardrobe_contract,
        wardrobe_prompt_block,
        wardrobe_rows_for_cast,
    )
    from pose_transition_anchor_gate import evaluate as evaluate_pose_anchors
    from minimax_h3_prompt_compiler import (
        compile_h3_prompt,
        validate_h3_prompt,
        validate_h3_transition_prompt_binding,
    )
    from video_physical_continuity_contract import (
        combat_prompt_block,
        enrich_unit_contract,
        interaction_topology_prompt_block,
        validate_physical_prompt_binding,
    )
    from role_semantic_prompt_gate import role_semantic_compact_prompt_block
    from sd2_background_ecology_contract import (
        build_background_ecology_contract,
        build_weather_visibility_contract,
        compile_background_ecology_prompt_block,
        compile_weather_visibility_prompt_block,
        validate_sd2_ecology_and_weather,
    )
    from sd2_required_prompt_field_gate import validate_required_sd2_field_coverage
    from audio_profile_binding import compile_audio_profile_binding
    from provider_scope_projection import build_provider_scope_projection


ROOT = Path(__file__).resolve().parents[1]
MODEL_PROMPT_POLICY_VERSION = "qingshan.seedance_model_prompt_complete.v9_non_bypass_field_lineage"
# Giggle accepts prompts up to 10,000 characters.  Keep a small transport
# margin, but do not discard required map/identity/dialogue/role-lock material
# merely to satisfy an arbitrary 8k authoring cap.
MAX_MODEL_PROMPT_CHARS = 9900
FORBIDDEN_MODEL_PROMPT_TOKENS = (
    "sha256",
    "GLOBAL-SPACE-",
    "LOC-",
    "SUB-",
    "PF-",
    "generation_prompt_failure_memory_ref",
    "identity_card_required",
    "【空间层级】",
    "【起始锚点】",
    "【逐节拍完整合同】",
    "【历史失败防复犯绑定】",
)

NATIVE_VIDEO_MODEL_RESOLUTIONS = {
    # Giggle's registered SD2 multi-reference route is provider-native 720p
    # (480p is intentionally not a production target).  Higher delivery
    # rasters must be produced by the release upscaler, never mislabeled here.
    "seedance-2.0-pro": {"720p"},
    # H3: 480p or 768p, fixed per episode by lines/nalu/runtime/tools/nalu_video_model.py (owner 2026-11-12)
    "MiniMax-H3": {"480p", "768p"},
}


def model_display_name(model: str) -> str:
    return {
        "seedance-2.0-pro": "seedance-2.0-pro（SD2 标准版）",
        "MiniMax-H3": "MiniMax-H3",
    }.get(model, model)


def load(path: Path) -> dict[str, Any]:
    return json.loads(path.read_text(encoding="utf-8"))


def digest(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def resolve(value: str) -> Path:
    path = Path(value)
    return path if path.is_absolute() else ROOT / path


def relative(path: Path) -> str:
    return str(path.resolve().relative_to(ROOT))


def build_writer_agent_provenance(
    directing_script_path: Path, generation_contract_path: Path
) -> dict[str, str]:
    """Bind immutable Writer sources every time a preflight config is rebuilt."""
    return {
        "status": "PASS",
        "provenance_type": "claude_writer_script",
        "source_script": relative(directing_script_path),
        "source_script_sha256": digest(directing_script_path),
        "production_manifest": relative(generation_contract_path),
        "production_manifest_sha256": digest(generation_contract_path),
    }


def normalized_weather(value: object) -> str:
    return str(value or "").strip().upper()


def action_timeline(unit: dict[str, Any]) -> list[dict[str, Any]]:
    """Expand authored beats into <=3s physical phases for the density gate.

    A long spoken beat is not permission for the model to hold or repeat one
    gesture.  Each phase advances contact -> reaction -> settled result while
    preserving one causal action and one final state.
    """
    rows: list[dict[str, Any]] = []
    cursor = 0.0
    specs = unit["ordered_prompt_specs"]
    source_total = sum(
        max(0.001, float((spec.get("action") or {}).get("t1_seconds", 0)) - float((spec.get("action") or {}).get("t0_seconds", 0)))
        for spec in specs
    )
    target_total = float(unit["duration_seconds"])
    scale = target_total / source_total
    for index, spec in enumerate(specs):
        action = spec.get("action") or {}
        source_duration = float(action.get("t1_seconds", 0)) - float(action.get("t0_seconds", 0))
        cast = [str(row.get("character")) for row in spec.get("cast") or [] if row.get("character")]
        props = [str(row.get("prop")) for row in spec.get("props") or [] if row.get("prop")]
        space = spec.get("space") or {}
        subject = "、".join(cast or props) or "场内物件"
        contact = "、".join(props) or str(space.get("subspace") or space.get("location") or "地面与空气")
        primary = str(action.get("primary_action") or action.get("start_state") or "").strip()
        terminal = str(action.get("completion_state") or primary).strip()
        # Provider durations can be increased for dialogue-safe tails.  Expand
        # each authored beat proportionally and subdivide the *actual* span so
        # no generated prompt carries a stale, multi-second static action phase.
        target_span = source_duration * scale
        phase_count = max(1, int(math.ceil(target_span / 3.0)))
        phase_duration = target_span / phase_count
        for phase_index in range(phase_count):
            start = cursor
            end = round(cursor + phase_duration, 3)
            if index == len(specs) - 1 and phase_index == phase_count - 1:
                end = float(unit["duration_seconds"])
            if phase_count == 1:
                phase_action = primary
                phase_terminal = terminal
                phase_state = f"{action.get('start_state') or primary} -> {terminal}"
            elif phase_index == 0:
                phase_action = f"{primary}；先完成接触或开口起势"
                phase_terminal = "接触点已成立，视线开始承接事件"
                phase_state = f"{action.get('start_state') or primary} -> 接触点成立"
            elif phase_index == phase_count - 1:
                phase_action = "眼神、下颌与肩颈沿既定因果继续响应"
                phase_terminal = terminal
                phase_state = f"接触后的身体响应 -> {terminal}"
            else:
                phase_action = "接触后的眼神与下颌承接事件，重心继续沿既定方向移动"
                phase_terminal = "肩颈与重心抵达终态前的连续中间态"
                phase_state = "接触点成立 -> 身体响应中间态"
            rows.append({
                "start_seconds": start,
                "end_seconds": end,
                "source_spec_index": index,
                "phase_index": phase_index + 1,
                "phase_count": phase_count,
                "actions": [
                    f"主体={subject}；动作={phase_action}；接触点={contact}；"
                    f"方向={action.get('motion_direction') or '由起态连续走向结果态'}；终态={phase_terminal}"
                ],
                "state_change": phase_state,
                "action_budget_seconds": round(end - start, 3),
            })
            cursor = end
    return rows


def beat_timeline(unit: dict[str, Any]) -> list[dict[str, float]]:
    """Return one full prompt span per authored beat, independent of density phases."""
    rows: list[dict[str, float]] = []
    cursor = 0.0
    specs = unit["ordered_prompt_specs"]
    for index, spec in enumerate(specs):
        action = spec.get("action") or {}
        source_duration = float(action.get("t1_seconds", 0)) - float(action.get("t0_seconds", 0))
        end = round(cursor + source_duration, 3)
        if index == len(specs) - 1:
            end = float(unit["duration_seconds"])
        rows.append({"start_seconds": cursor, "end_seconds": end})
        cursor = end
    return rows


def _unique(values: list[str]) -> list[str]:
    result: list[str] = []
    for value in values:
        text = str(value or "").strip()
        if text and text not in result:
            result.append(text)
    return result


def _spoken_text(raw: str) -> str:
    speaker, separator, spoken = raw.partition("：")
    return spoken.strip() if separator and speaker.strip() else raw.strip()


def _same_phrase(left: str, right: str) -> bool:
    punctuation = "，。！？；：、,.!?;:‘’“”\"' "
    return left.strip(punctuation) == right.strip(punctuation)


def _trim_sentence_end(value: str) -> str:
    return value.strip().rstrip("。！？；,.!?; ")


def compact_beat_line(spec: dict[str, Any], timeline: dict[str, Any]) -> str:
    action = spec.get("action") or {}
    dialogue = str(spec.get("dialogue") or "").strip()
    spoken = _spoken_text(dialogue)
    primary = _trim_sentence_end(str(action.get("primary_action") or ""))
    terminal = _trim_sentence_end(str(action.get("completion_state") or ""))
    start = float(timeline["start_seconds"])
    end = float(timeline["end_seconds"])
    cast = _unique([str(row.get("character") or "") for row in spec.get("cast") or []])
    props = _unique([str(row.get("prop") or "") for row in spec.get("props") or []])
    subject = "、".join(cast)
    if dialogue and _same_phrase(primary, spoken):
        visual = terminal or _trim_sentence_end(str(action.get("start_state") or ""))
    else:
        visual = primary or terminal
        if terminal and not _same_phrase(visual, terminal):
            visual = f"{_trim_sentence_end(visual)}，最终{terminal}"
    # nalu SUPERVISOR_ORDERS seq=29 规则 7a (Roger 2026-09-18): when the authored action carries a
    # `performance` column (emotion / body_action / delivery) it leads the beat text, and the
    # `constraints` column is compressed into ONE trailing sentence; legacy contracts without the
    # columns compile exactly as before.
    perf = action.get("performance") if isinstance(action.get("performance"), dict) else None
    if perf:
        triad = "，".join(_trim_sentence_end(str(perf.get(k) or "")) for k in ("emotion", "body_action", "delivery") if perf.get(k))
        visual = f"{triad}；{visual}" if visual and triad else (triad or visual)
    starts_with_named_cast = any(visual.startswith(name) for name in cast)
    performance = f"{subject}：{visual}" if subject and visual and not starts_with_named_cast else visual or subject
    if dialogue:
        speaker, _, words = dialogue.partition("：")
        words = words.strip()
        performance = f"{_trim_sentence_end(performance)}；{speaker.strip()}说：“{words}”" if performance else f"{speaker.strip()}说：“{words}”"
    suffix = "" if len(performance) >= 2 and performance.endswith("”") and performance[-2] in "。！？" else "。"
    performance_contract = compile_performance_clause(spec)
    visualization = spec.get("action_visualization") or {}
    readability = (
        f"可读性目的={visualization.get('purpose_and_stake')}；"
        f"不可见因素={visualization.get('invisible_factor')}；"
        f"可见现象={visualization.get('visible_phenomenon')}；"
        f"自检={visualization.get('readability_self_check')}。"
        if visualization else ""
    )
    scene = spec.get("scene_state") or {}
    space_lock = (
        f"时间={scene.get('time')}；综合色调={scene.get('palette')}。"
    )
    physics = (
        f"分类={action['action_kind']}；起始动态={action['start_state']}；"
        f"接触={action['contact_point']}；方向={action['motion_direction']}；"
        f"因果={action['physical_causality']}；微表情设计={action['microexpression_design']}；"
        f"物理动作设计={action['physical_action_design']}"
    )
    constraints = action.get("constraints") if isinstance(action.get("constraints"), list) else []
    constraints_clause = ("禁：" + "、".join(_trim_sentence_end(str(x)) for x in constraints if str(x).strip()) + "。") if constraints else ""
    return (
        f"{start:g}–{end:g}秒：{space_lock}{performance}{suffix} 物理动作链：{physics}。"
        + f"逐镜摄影={spec.get('writer_camera_instruction')}；镜头处理={spec.get('writer_shot_treatment')}；"
        + f"写手表情弧={spec.get('writer_expression_arc')}。"
        + (f"道具连续：{'、'.join(props)}只按本拍动作受力与位移，归属不变。" if props else "")
        + readability
        + f"表演硬锁：{performance_contract}。"
        + constraints_clause
    )


def validate_model_prompt(text: str, *, source_id: str) -> dict[str, Any]:
    if "【任务】" in text and "【时间轴】" in text:
        try:
            from tools.provider_contract_boundary import validate_provider_prompt_boundary
        except ModuleNotFoundError:
            from provider_contract_boundary import validate_provider_prompt_boundary
        failures = [
            f"MODEL_PROMPT_REQUIRED_SECTION_MISSING:{source_id}:{marker}"
            for marker in ("【任务】", "【锚点】", "【时间轴】", "【摄影】", "【声音】", "【限制】")
            if marker not in text
        ]
        boundary = validate_provider_prompt_boundary(
            text, source_id=source_id, model_family="SEEDANCE_2"
        )
        failures.extend(boundary["failures"])
        return {
            "policy": "qingshan.seedance2_prompt.v2_compact_execution_ir",
            "status": "PASS" if not failures else "FAIL",
            "source_id": source_id,
            "character_count": len(text),
            "failures": failures,
        }
    failures: list[str] = []
    if len(text) > MAX_MODEL_PROMPT_CHARS:
        failures.append(f"MODEL_PROMPT_TOO_LONG:{source_id}:{len(text)}>{MAX_MODEL_PROMPT_CHARS}")
    for token in FORBIDDEN_MODEL_PROMPT_TOKENS:
        if token in text:
            failures.append(f"MODEL_PROMPT_CONTAINS_MACHINE_TOKEN:{source_id}:{token}")
    if text.count("【天气硬合同】") != 1:
        failures.append(f"MODEL_PROMPT_WEATHER_CONTRACT_COUNT:{source_id}:{text.count('【天气硬合同】')}")
    required_sections = (
        "【节拍】", "【同任务原生声音】", "【镜头硬合同】",
        "【地图与空间硬合同】",
        "【视觉与现场声硬合同】", "【转场硬合同】", "【节拍内连续性硬合同】",
        "【服装身份硬合同】", "【对白安全切点】",
        "【角色声线与发声实体硬合同】",
        "【背景生态硬合同】", "【天气可见性硬合同】",
        "【逐拍负面限制】",
    )
    if any(section not in text for section in required_sections):
        failures.append(f"MODEL_PROMPT_REQUIRED_SECTION_MISSING:{source_id}")
    for marker in ("入场边界=", "入场预留=", "出场边界=", "片尾转场预留="):
        if text.count(marker) != 1:
            failures.append(f"MODEL_PROMPT_TRANSITION_MARKER_COUNT:{source_id}:{marker}:{text.count(marker)}")
    for phrase in ("镜头随主要动作平稳调整景别", "跟随主要动作", "平稳调整景别"):
        if phrase in text:
            failures.append(f"MODEL_PROMPT_GENERIC_CAMERA_LANGUAGE:{source_id}:{phrase}")
    return {
        "policy": MODEL_PROMPT_POLICY_VERSION,
        "status": "PASS" if not failures else "FAIL",
        "source_id": source_id,
        "character_count": len(text),
        "max_character_count": MAX_MODEL_PROMPT_CHARS,
        "forbidden_tokens": list(FORBIDDEN_MODEL_PROMPT_TOKENS),
        "failures": failures,
    }


def validate_transition_prompt_binding(text: str, unit: dict[str, Any]) -> dict[str, Any]:
    source_id = str(unit.get("unit_id") or "UNKNOWN")
    if "【任务】" in text and "【时间轴】" in text:
        transition = unit.get("incoming_transition_contract") or unit.get("outgoing_transition_contract")
        failures = []
        if transition and not any(marker in text for marker in ("开场承接：", "结尾交棒：")):
            failures.append(f"TRANSITION_SEMANTIC_BRIDGE_MISSING:{source_id}")
        return {
            "schema": "qingshan.transition_prompt_binding.v2_compact_semantic_bridge",
            "status": "PASS" if not failures else "FAIL",
            "unit_id": source_id,
            "failures": failures,
        }
    expected_clause = "【转场硬合同】" + compile_transition_prompt(unit)
    failures: list[str] = []
    if text.count(expected_clause) != 1:
        failures.append(f"TRANSITION_PROMPT_EXACT_BINDING_MISMATCH:{source_id}")
    incoming = unit.get("incoming_transition_contract")
    outgoing = unit.get("outgoing_transition_contract")
    expected_ids = [
        incoming["boundary_id"] if incoming else "SEQUENCE_START",
        outgoing["boundary_id"] if outgoing else "SEQUENCE_END",
    ]
    for boundary in expected_ids:
        if text.count(boundary) != 1:
            failures.append(f"TRANSITION_PROMPT_BOUNDARY_ID_COUNT:{source_id}:{boundary}:{text.count(boundary)}")
    return {
        "schema": "qingshan.transition_prompt_binding.v1",
        "status": "PASS" if not failures else "FAIL",
        "unit_id": source_id,
        "incoming_boundary_id": expected_ids[0],
        "outgoing_boundary_id": expected_ids[1],
        "incoming_transition_present": incoming is not None,
        "outgoing_transition_present": outgoing is not None,
        "failures": failures,
    }


def prompt_text(unit: dict[str, Any], memory_rules: list[dict[str, Any]] | None = None) -> str:
    model = str(unit.get("model") or "seedance-2.0-pro")
    if model != "seedance-2.0-pro":
        raise ValueError(
            f"Seedance prompt compiler cannot serialize {model}; use tools.video_prompt_compiler"
        )
    # V2 compiler: contracts remain structured and immutable; only compact
    # provider-executable semantics cross this boundary.
    try:
        from tools.provider_contract_boundary import (
            assert_structured_contract_unchanged,
            begin_provider_compile,
        )
        from tools.sd2_provider_prompt_renderer import render_sd2_prompt
        from tools.video_execution_plan_compiler import compile_video_execution_plan
        from tools.role_semantic_prompt_gate import validate_role_semantics_structure
    except ModuleNotFoundError:
        from provider_contract_boundary import (
            assert_structured_contract_unchanged,
            begin_provider_compile,
        )
        from sd2_provider_prompt_renderer import render_sd2_prompt
        from video_execution_plan_compiler import compile_video_execution_plan
        from role_semantic_prompt_gate import validate_role_semantics_structure
    working, source_sha = begin_provider_compile(unit)
    working["model"] = model
    role_failures = validate_role_semantics_structure(working)
    if role_failures:
        raise ValueError(";".join(role_failures))
    plan = compile_video_execution_plan(working)
    compact_text, _receipt = render_sd2_prompt(working, plan)
    immutable = assert_structured_contract_unchanged(
        unit, source_sha, source_id=str(unit.get("unit_id") or "UNKNOWN")
    )
    if immutable["status"] != "PASS":
        raise ValueError(";".join(immutable["failures"]))
    return compact_text

    # Legacy compiler retained below only as migration reference; execution
    # returns above and cannot dump its machine contracts into provider text.
    unit.setdefault("background_ecology_contract", build_background_ecology_contract(unit))
    unit.setdefault("weather_visibility_contract", build_weather_visibility_contract(unit))
    unit["internal_transition_contracts"] = validate_internal_transition_sequence(unit)
    specs = unit["ordered_prompt_specs"]
    first = specs[0]
    weather = normalized_weather((first.get("scene_state") or {}).get("weather"))
    cast = _unique([
        str(row.get("character") or "")
        for spec in specs
        for row in spec.get("cast") or []
    ])
    props = _unique([
        str(row.get("prop") or "")
        for spec in specs
        for row in spec.get("props") or []
    ])
    palette = str((first.get("scene_state") or {}).get("palette") or "").strip()
    beat_lines = [compact_beat_line(spec, timeline) for spec, timeline in zip(specs, beat_timeline(unit))]
    camera_line = compile_camera_prompt(unit.get("camera_plan"), source_id=str(unit["unit_id"]))
    visual_sound_line = compile_visual_sound_clause(specs)
    ecology_weather_gate = validate_sd2_ecology_and_weather(unit)
    if ecology_weather_gate["status"] != "PASS":
        raise ValueError(";".join(ecology_weather_gate["failures"]))
    ecology_line = compile_background_ecology_prompt_block(
        ecology_weather_gate["background_ecology"]
    )
    weather_visibility_line = compile_weather_visibility_prompt_block(
        ecology_weather_gate["weather_visibility"]
    )
    wardrobe_line = wardrobe_prompt_block(unit)
    dialogue_windows = compile_dialogue_windows(unit)
    voice_contract = validate_speaker_voice_contract(unit)
    if voice_contract["status"] != "PASS":
        raise ValueError(";".join(voice_contract["failures"]))
    voice_line = speaker_voice_prompt_block(unit, model_family="seedance2")
    dialogue_safety_line = (
        "本单元无对白；转场预留内只保留现场声与动作结果。"
        if not dialogue_windows
        else "；".join(
            f"节拍{row['spec_index'] + 1}对白仅在{row['start_seconds']:g}–{row['end_seconds']:g}秒，"
            f"随后闭口并至少保留{row['safety_pad_seconds']:g}秒安全尾柄"
            for row in dialogue_windows
        ) + "。任何对白不得进入片尾转场预留，不得以裁字、抢速或硬切完成时长。"
    )
    role_locks = [
        role_semantic_compact_prompt_block(spec["role_semantic_disambiguation"])
        for spec in specs
        if isinstance(spec.get("role_semantic_disambiguation"), dict)
    ]
    if len(role_locks) != len(specs):
        raise ValueError(f"{unit['unit_id']} missing per-beat role semantic disambiguation")
    negative_constraints = _unique([
        str(value)
        for spec in specs
        for value in spec.get("negative_prompts") or []
    ])
    if not negative_constraints:
        raise ValueError(f"{unit['unit_id']} missing per-beat negative constraints")
    scene_parts = [weather]
    if palette:
        scene_parts.append(f"综合色调={palette}")
    if cast:
        scene_parts.append("人物=" + "、".join(cast))
    if props:
        scene_parts.append("关键道具=" + "、".join(props))
    resolution = str(unit.get("resolution") or "720p")
    aspect_ratio = str(unit.get("aspect_ratio") or "9:16")
    lines = [
        f"【视频任务】{unit['duration_seconds']}秒，{'横屏' if aspect_ratio == '16:9' else '竖屏'}{aspect_ratio}，{resolution}，{model_display_name(model)}；写实古装悬疑剧。",
        f"【天气硬合同】weather={weather}",
        "【场景与人物】" + "；".join(scene_parts) + "。使用随任务传入的参考图保持人物面孔、服装、场景和道具一致。",
        "【服装身份硬合同】" + wardrobe_line,
        "【角色声线与发声实体硬合同】" + voice_line,
        "【地图与空间硬合同】全段只在随任务参考图和起始锚点已确认的同一完整地图子空间内推进；"
        "固定门窗、廊柱、栏杆、桌案、楼梯、墙面、出入口与人物站位不得漂移、互换或跳跃；"
        "子空间变化只可通过已声明的连续动作或明确切镜发生。",
        "【镜头硬合同】" + camera_line,
        "【转场硬合同】" + compile_transition_prompt(unit),
        "【节拍内连续性硬合同】" + compile_internal_transition_prompt(unit),
        "【视觉与现场声硬合同】" + visual_sound_line,
        "【背景生态硬合同】" + ecology_line,
        "【天气可见性硬合同】" + weather_visibility_line,
        "【逐拍负面限制】" + "；".join(negative_constraints) + "。",
        "【对白安全切点】" + dialogue_safety_line,
        "【角色语义消歧硬锁】" + "\n".join(role_locks),
        "【表演连续性】严格按节拍内连续性硬合同执行连续动作、揭示或明确切镜；不得把不同人物变成同一个人，不得用变脸、换衣或同位置替换冒充角色交接；摄影机只执行镜头硬合同声明的运动。",
        (
            "【失败后全量表演重写】" + str(unit.get("reroll_performance_directive") or "")
            + "；该指令只改变本次重试的动作节拍、可见运动和对白演绎，不改变身份、服装、地图、天气、镜头类型、时长或对白文字。"
            if unit.get("reroll_performance_directive") else None
        ),
        "【肢体与接触拓扑】" + interaction_topology_prompt_block(unit) if interaction_topology_prompt_block(unit) else "【肢体与接触拓扑】本单元无需要额外声明的肢体/道具接触。",
        "【打斗镜头语言】" + combat_prompt_block(unit, model_family="seedance2") if combat_prompt_block(unit, model_family="seedance2") else "【动作分类】本单元为非对抗剧情段，不使用武力冲突镜头语法。",
        "【节拍】",
        *beat_lines,
        "【同任务原生声音】精确保留上述对白及本任务生成的环境声、拟音和动作声；对白只说一次、不改词、不换说话人；每句只由角色声线硬合同指定的具名角色发声并匹配该角色口型，无对白人物闭口；禁止 TTS、旧音轨、跨任务音轨和默认 BGM。",
        "【关键限制】无字幕、水印、可读文字、人物身份漂移、静态帧、数字推拉、循环动作、冻结或变速补时；不得漏拍或重排节拍。",
    ]
    text = "\n".join(line for line in lines if line is not None) + "\n"
    validation = validate_model_prompt(text, source_id=str(unit["unit_id"]))
    if validation["status"] != "PASS":
        raise ValueError(";".join(validation["failures"]))
    transition_binding = validate_transition_prompt_binding(text, unit)
    if transition_binding["status"] != "PASS":
        raise ValueError(";".join(transition_binding["failures"]))
    physical_binding = validate_physical_prompt_binding(
        text, unit, model_family="seedance2"
    )
    if physical_binding["status"] != "PASS":
        raise ValueError(";".join(physical_binding["failures"]))
    required_field_coverage = validate_required_sd2_field_coverage(unit, text)
    if required_field_coverage["status"] != "PASS":
        raise ValueError(";".join(required_field_coverage["failures"]))
    return text


def _collective_apply(unit: dict[str, Any], compile_fn: Any) -> dict[str, Any] | None:
    """tools/collective_learning/runtime_wiring.apply_to_grouped_unit, or None when not opted in."""
    if not os.environ.get("QINGSHAN_KNOWLEDGE_RUN_LOCK"):
        return None
    try:
        from tools.collective_learning import runtime_wiring
    except ModuleNotFoundError:
        from collective_learning import runtime_wiring
    return runtime_wiring.apply_to_grouped_unit(unit, compile_fn,
                                                entrypoint="compile_grouped_seedance_manifest.compile_final_prompts")


def compile_final_prompts(units: list[dict[str, Any]], final_prompt_dir: Path) -> list[dict[str, Any]]:
    """Strict final provider prompts (the v4 runtime path, ``--final-prompt-dir``).

    Collective learning (opt-in; inert unless this run carries a knowledge lock): selected
    advisories are written into each SD2 unit's source contract fields BEFORE the strict
    compile, so the prompt written here, the grouped manifest unit the finalizer turns into a
    task, and the paid boundary's re-compile all carry the same text.  H3 units are applied at
    their final render (build_nalu_preproduction.render_h3_final_prompts).
    """
    try:
        from tools.video_prompt_compiler import compile_model_prompt, validate_model_prompt_for_model, compile_receipt
    except ModuleNotFoundError:
        from video_prompt_compiler import compile_model_prompt, validate_model_prompt_for_model, compile_receipt
    final_prompt_dir.mkdir(parents=True, exist_ok=True)
    final_rows = []
    for unit in units:
        unit["action_timeline"] = action_timeline(unit)
        density = validate_action_timeline(unit["action_timeline"], unit["duration_seconds"], source_id=unit["unit_id"])
        if density["status"] != "PASS":
            raise ValueError(";".join(density["failures"]))
        knowledge = _collective_apply(unit, lambda amended: compile_model_prompt(amended, []))
        text = compile_model_prompt(unit, [])
        prompt_path = final_prompt_dir / f"{unit['unit_id']}.txt"
        prompt_path.write_text(text, encoding="utf-8")
        contract = validate_model_prompt_for_model(text, model=unit["model"], source_id=unit["unit_id"], unit=unit)
        if contract.get("status") != "PASS":
            raise ValueError(f"{unit['unit_id']} final prompt contract: " + ";".join(contract.get("failures") or []))
        row = {"unit_id": unit["unit_id"], "path": str(prompt_path), "sha256": digest(prompt_path),
               "runes": len(text), "model_prompt_contract": contract, "compile_receipt": compile_receipt(unit["unit_id"])}
        if knowledge:
            row["knowledge_adoption"] = {k: v for k, v in knowledge.items() if not k.startswith("pristine_")}
        final_rows.append(row)
    return final_rows


def write_preflight_artifacts(
    manifest: dict[str, Any], grouping_path: Path, prompt_dir: Path,
    scene_authority_path: Path, complete_path: Path, density_path: Path,
    dialogue_path: Path, failure_memory_path: Path, first_pass_policy_path: Path, config_path: Path,
    beat_sheet_path: Path, script_readiness_report_path: Path, script_density_source_path: Path,
    script_density_report_path: Path,
    directing_script_path: Path, generation_contract_path: Path, supervisor_report_path: Path,
) -> None:
    prompt_dir.mkdir(parents=True, exist_ok=True)
    scene_rows: list[dict[str, str]] = []
    seen_scenes: set[str] = set()
    prompt_rows: list[dict[str, Any]] = []
    density_rows: list[dict[str, Any]] = []
    dialogue_rows: list[dict[str, Any]] = []
    tasks: list[dict[str, Any]] = []
    dialogue_index = 0
    memory = load(failure_memory_path)
    generation_contract = load(generation_contract_path)
    audio_profile_binding = compile_audio_profile_binding(
        generation_contract, contract_path=generation_contract_path
    )
    memory_rules = memory.get("rules") or []
    known_failure_ids = [str(row["id"]) for row in memory_rules if row.get("id")]
    for unit in manifest["units"]:
        unit["action_timeline"] = action_timeline(unit)
        density = validate_action_timeline(unit["action_timeline"], unit["duration_seconds"], source_id=unit["unit_id"])
        density_rows.append(density)
        if density["status"] != "PASS":
            raise ValueError(";".join(density["failures"]))
        weather = normalized_weather((unit["ordered_prompt_specs"][0].get("scene_state") or {}).get("weather"))
        if unit["scene_id"] not in seen_scenes:
            seen_scenes.add(unit["scene_id"])
            scene_rows.append({"scene_id": unit["scene_id"], "weather": weather})
        prompt_path = prompt_dir / f"{unit['unit_id']}.txt"
        try:
            from tools.video_prompt_compiler import (
                compile_model_prompt,
                validate_model_prompt_for_model,
                validate_transition_prompt_for_model,
            )
        except ModuleNotFoundError:
            from video_prompt_compiler import (
                compile_model_prompt,
                validate_model_prompt_for_model,
                validate_transition_prompt_for_model,
            )
        compiled_prompt = compile_model_prompt(unit, memory_rules)
        prompt_path.write_text(compiled_prompt, encoding="utf-8")
        prompt_sha = digest(prompt_path)
        model_prompt_contract = validate_model_prompt_for_model(
            compiled_prompt, model=unit["model"], source_id=unit["unit_id"], unit=unit
        )
        transition_prompt_binding = validate_transition_prompt_for_model(
            compiled_prompt, unit, model=unit["model"]
        )
        if unit["model"] != "MiniMax-H3":
            required_prompt_field_coverage = validate_required_sd2_field_coverage(unit, compiled_prompt)
        if transition_prompt_binding["status"] != "PASS":
            raise ValueError(";".join(transition_prompt_binding["failures"]))
        task_dialogue: list[dict[str, str]] = []
        for spec in unit["ordered_prompt_specs"]:
            raw = str(spec.get("dialogue") or "").strip()
            if not raw:
                continue
            dialogue_index += 1
            dia_id = f"{manifest['episode']}-DIA-{dialogue_index:03d}"
            speaker, separator, spoken_text = raw.partition("：")
            if not separator or not speaker.strip() or not spoken_text.strip():
                raise ValueError(f"{unit['unit_id']} dialogue must use speaker：text format: {raw}")
            task_dialogue.append({"dia_id": dia_id, "speaker": speaker.strip(), "spoken_text": spoken_text.strip()})
            dialogue_rows.append({
                "dia_id": dia_id, "video_unit_id": unit["unit_id"], "speaker": speaker.strip(),
                "spoken_text": spoken_text.strip(), "status": "PASS",
                "speaker_id": next(
                    row["speaker_entity_id"]
                    for row in unit["speaker_voice_contract"]["bindings"]
                    if row["speaker"] == speaker.strip()
                ),
                "audio_mode": "CANONICAL_NATIVE_VOICE_STYLE_REFERENCE_WITH_EXACT_TEXT_PROMPT",
                "rights_cleared_model_native": True, "external_voice_reference": True,
                "unverified_clone_prohibited": True,
                "path": next(
                    row.get("voice_reference")
                    for row in unit["speaker_voice_contract"]["bindings"]
                    if row["speaker"] == speaker.strip()
                ),
                "sha256": next(
                    row.get("voice_reference_sha256")
                    for row in unit["speaker_voice_contract"]["bindings"]
                    if row["speaker"] == speaker.strip()
                ),
                "remote_asset_id": next(
                    row["voice_reference_asset_id"]
                    for row in unit["speaker_voice_contract"]["bindings"]
                    if row["speaker"] == speaker.strip()
                ),
                "same_video_task_native_audio_required": True,
            })
        prompt_rows.append({
            "unit_id": unit["unit_id"], "scene_id": unit["scene_id"], "weather": weather,
            "prompt_path": relative(prompt_path), "prompt_sha256": prompt_sha,
            "camera_signature": camera_signature(unit["camera_plan"]),
            "camera_plan": unit["camera_plan"],
            "model_prompt_contract": model_prompt_contract,
            "transition_prompt_binding": transition_prompt_binding,
            "background_ecology_contract": unit.get("background_ecology_contract"),
            "weather_visibility_contract": unit.get("weather_visibility_contract"),
            "required_prompt_field_coverage": (
                required_prompt_field_coverage if unit["model"] == "seedance-2.0-pro" else None
            ),
            "machine_contract_location": "GROUPED_MANIFEST_UNIT_FIELDS_NOT_MODEL_PROMPT",
        })
        voice_transport = task_voice_transport(unit, task_dialogue)
        tasks.append({
            "task_key": f"{unit['unit_id']}-VIDEO-A1", "unit_id": unit["unit_id"],
            "tool_type": "video_generation", "model": unit["model"], "resolution": unit["resolution"],
            "prompt_file": relative(prompt_path), "prompt_sha256": prompt_sha,
            "dialogue": task_dialogue, "native_dialogue_required": bool(task_dialogue),
            "visual_tier": "CORE", "minimum_score_100": 80.0,
            "prompt_failure_modes_applied": known_failure_ids,
            "prompt_failure_modes_not_applicable": [],
            "generation_audio_profile_id": audio_profile_binding["resolved_audio_profile_id"],
            "audio_profile_binding": audio_profile_binding,
            "model_prompt_contract": model_prompt_contract,
            "transition_prompt_binding": transition_prompt_binding,
            **voice_transport,
            "machine_contract": {
                "grouped_manifest_unit_id": unit["unit_id"],
                "scene_id": unit["scene_id"],
                "weather": weather,
                "reference_images": unit["reference_images"],
                "action_timeline": unit["action_timeline"],
                "ordered_prompt_specs": unit["ordered_prompt_specs"],
                "speaker_voice_contract": unit["speaker_voice_contract"],
                "wardrobe_contract": unit["wardrobe_contract"],
                "dialogue_cut_safety": unit["dialogue_cut_safety"],
                "pose_transition_anchor_gate": unit["pose_transition_anchor_gate"],
                "editorial_shot_ids": unit["editorial_shot_ids"],
                "internal_transition_contracts": unit["internal_transition_contracts"],
                "camera_plan": unit["camera_plan"],
                "incoming_transition_contract": unit.get("incoming_transition_contract"),
                "outgoing_transition_contract": unit.get("outgoing_transition_contract"),
                "persistent_state_contract": unit.get("persistent_state_contract"),
                "shot_state_contracts": unit.get("shot_state_contracts") or [],
                "event_boundary_decision": event_decision,
                "opening_anchor_contract": opening_contract,
                "start_frame_semantic_contract": unit.get("start_frame_semantic_contract"),
                "background_ecology_contract": unit.get("background_ecology_contract"),
                "weather_visibility_contract": unit.get("weather_visibility_contract"),
                "required_prompt_field_coverage": (
                    required_prompt_field_coverage if unit["model"] == "seedance-2.0-pro" else None
                ),
                "prompt_failure_mode_ids": known_failure_ids,
            },
            "provider_post_allowed": False, "remote_task_id": None, "paid_attempt": 0,
        })
    scene_authority_path.parent.mkdir(parents=True, exist_ok=True)
    complete_path.parent.mkdir(parents=True, exist_ok=True)
    density_path.parent.mkdir(parents=True, exist_ok=True)
    config_path.parent.mkdir(parents=True, exist_ok=True)
    scene_authority_path.write_text(json.dumps({
        "schema": "qingshan.scene_state_authority.v1", "episode": manifest["episode"], "scene_state": scene_rows,
    }, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    complete_path.write_text(json.dumps({
        "schema": "qingshan.complete_video_prompt_manifest.v1", "episode": manifest["episode"],
        "status": "PASS", "unit_count": len(prompt_rows), "all_units_have_prompt": True,
        "source_plan": relative(grouping_path), "source_plan_sha256": digest(grouping_path),
        "source_scene_authority": relative(scene_authority_path),
        "source_scene_authority_sha256": digest(scene_authority_path), "rows": prompt_rows,
    }, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    density_path.write_text(json.dumps({
        "schema": "qingshan.video_prompt_action_density_batch.v1", "episode": manifest["episode"],
        "status": "PASS", "unit_count": len(density_rows), "results": density_rows, "failures": [],
    }, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    dialogue_path.parent.mkdir(parents=True, exist_ok=True)
    dialogue_path.write_text(json.dumps({
        "schema": "qingshan.dialogue_manifest.v1", "episode": manifest["episode"],
        "status": "PASS", "line_count": len(dialogue_rows), "rows": dialogue_rows,
        "audio_policy": "MODEL_NATIVE_PERFORMANCE_WITH_CANONICAL_VOICE_REFERENCE_AND_EXACT_SPEAKER_BINDING",
    }, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    config_path.write_text(json.dumps({
        "schema": "qingshan.episode_parallel_batch.config.v1", "episode": manifest["episode"],
        "status": "PREFLIGHT_ONLY_NO_PROVIDER_POST", "complete_video_prompt_manifest_ref": relative(complete_path),
        "scene_contract_ref": relative(scene_authority_path), "dialogue_manifest_ref": relative(dialogue_path),
        "generation_first_pass_policy_ref": relative(first_pass_policy_path),
        "generation_first_pass_policy_sha256": digest(first_pass_policy_path),
        "generation_prompt_failure_memory_ref": relative(failure_memory_path),
        "generation_prompt_failure_memory_sha256": digest(failure_memory_path),
        "script_gate": {
            "beat_sheet": relative(beat_sheet_path),
            "report": relative(script_readiness_report_path),
        },
        "script_density_gate": {
            "script": relative(script_density_source_path),
            "review": relative(script_density_report_path),
            "episode": manifest["episode"],
        },
        "writer_agent_provenance": build_writer_agent_provenance(
            directing_script_path, generation_contract_path
        ),
        "audio_profile_binding": audio_profile_binding,
        "supervisor_script_gate_report": relative(supervisor_report_path),
        "tasks": tasks,
    }, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def _evaluate_combat_fights(units: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Scene-level COMBAT_EXCHANGE_V1 accounting over the compiled units.

    A fight is a scene: units within it are shots of the same bout. Only units that carry combat
    beats are compiled into plans (a compile failure here is a real failure and must surface), and
    a scene with a single exchange unit is still judged — that is the shape Roger rejected.
    """
    try:
        from tools.video_execution_plan_compiler import compile_video_execution_plan
        from tools.combat_exchange_gate import evaluate_fight, policy_active, load_policy
    except ModuleNotFoundError:  # pragma: no cover - flat sys.path deployments
        from video_execution_plan_compiler import compile_video_execution_plan
        from combat_exchange_gate import evaluate_fight, policy_active, load_policy
    policy = load_policy()
    by_scene: dict[str, list[dict[str, Any]]] = {}
    for unit in units:
        beats = [spec for spec in unit.get("ordered_prompt_specs") or []
                 if str((spec.get("action") or {}).get("action_kind") or "").upper() == "COMBAT"]
        if not beats:
            continue
        if not policy_active(unit.get("episode") or unit.get("unit_id"),
                             unit.get("combat_exchange_policy"), policy):
            continue
        by_scene.setdefault(str(unit.get("scene_id") or unit.get("unit_id")), []).append(unit)
    reports = []
    # A declared fight_id is ONE bout wherever its rounds are cut (E15 2026-11-07: the 傅恩涛 bout runs
    # R1 in S11, R2-R3 in S12 and R4-R5 in S14; judged per scene, every slice had < 3 exchanges and the
    # gate failed a fight that has five).  Declared bouts are judged across scenes; units that declare
    # no fight_id are still judged together under their scene.
    declared_plans: dict[str, list[dict[str, Any]]] = {}
    for scene_id, scene_units in by_scene.items():
        plans = [compile_video_execution_plan({**unit, "scene_id": unit.get("scene_id") or scene_id})
                 for unit in scene_units]
        undeclared = []
        for plan in plans:
            fight_ids = sorted({str(beat.get("fight_id") or "").strip()
                                for beat in plan.get("beats") or [] if beat.get("fight_id")})
            if fight_ids:
                for fight_id in fight_ids:
                    declared_plans.setdefault(fight_id, []).append(plan)
            else:
                undeclared.append(plan)
        if undeclared:
            reports.append(evaluate_fight(undeclared, policy=policy, fight_key=scene_id))
    for fight_id, subset in declared_plans.items():
        reports.append(evaluate_fight(subset, policy=policy, fight_key=fight_id))
    return reports


def compile_manifest(grouping: dict[str, Any], anchors: dict[str, Any], editorial: dict[str, Any],
                     *, planning_only: bool = False, visual_culture_contract: dict[str, Any] | None = None,
                     character_entities: list[dict[str, Any]] | None = None,
                     dialogue_language: str = "zh",
                     fight_scope: tuple[dict[str, Any], dict[str, Any]] | None = None) -> dict[str, Any]:
    """``planning_only`` (nalu engine patch e13, 2026-09-12): compile the structured unit
    contracts BEFORE any keyframe exists, for the whole-batch prompt QA that
    tools/episode_prompt_batch_gate.py demands ahead of the first paid image POST
    (docs/WHOLE_BATCH_PROMPT_PREPRODUCTION.md: "Real media waits delay final references,
    never prompt authoring").  In this mode the anchor file is not required to exist, its
    sha is None, and the start-frame semantic contract is carried through unverified and
    marked ``planning_only``; nothing compiled here is a media admission and every unit is
    stamped ``submission_status: PLANNED_PROMPT_NOT_ADMISSION``.  The default (strict) path is
    byte-for-byte unchanged."""
    anchor_by_unit = {row["unit_id"]: row for row in anchors.get("units") or []}
    shot_by_id = {row["shot_id"]: row for row in editorial.get("shots") or []}
    units: list[dict[str, Any]] = []
    for unit in grouping.get("units") or []:
        unit_id = unit["unit_id"]
        anchor = anchor_by_unit.get(unit_id)
        if not anchor:
            raise ValueError(f"{unit_id} missing anchor decision")
        paths = anchor.get("reference_image_paths") or []
        if len(paths) != int(anchor.get("planned_reference_image_count", -1)):
            raise ValueError(f"{unit_id} anchor count mismatch")
        roles = (anchor.get("anchor_count_decision") or {}).get("anchor_roles") or []
        if len(roles) != len(paths):
            raise ValueError(f"{unit_id} anchor role count mismatch")
        source_transport = str(anchor.get("reference_transport_strategy") or "")
        references = []
        # optional, aligned with reference_image_paths: {"entity_id", "provider_entity_label"} for an
        # identity reference (NALU H3 units carry their locked plates here), null for a semantic anchor
        entity_rows = list(anchor.get("reference_entity_bindings") or [])
        for index, (value, role) in enumerate(zip(paths, roles)):
            entity = entity_rows[index] if index < len(entity_rows) and isinstance(entity_rows[index], dict) else {}
            path = resolve(value)
            if planning_only and not path.is_file():
                references.append({"path": value, "sha256": None, "role": role, **entity,
                                   "planning_placeholder": "NOT_ADMITTED_PLANNED_PROMPT_COMPILATION"})
                continue
            if not path.is_file():
                raise ValueError(f"{unit_id} anchor missing: {value}")
            references.append({"path": value, "sha256": digest(path), "role": role, **entity})
        shots = [shot_by_id[shot_id] for shot_id in unit["editorial_shot_ids"]]
        models = {str(row.get("model") or "") for row in shots}
        resolutions = {str(row.get("resolution") or "") for row in shots}
        aspect_ratios = {str(row.get("aspect_ratio") or "9:16") for row in shots}
        if len(models) != 1 or len(resolutions) != 1 or len(aspect_ratios) != 1:
            raise ValueError(f"{unit_id} mixes model, resolution, or aspect-ratio contracts")
        model = next(iter(models))
        resolution = next(iter(resolutions))
        aspect_ratio = next(iter(aspect_ratios))
        if model not in NATIVE_VIDEO_MODEL_RESOLUTIONS:
            raise ValueError(f"{unit_id} contains forbidden model: {model}")
        if resolution not in NATIVE_VIDEO_MODEL_RESOLUTIONS[model]:
            raise ValueError(f"{unit_id} contains non-native resolution {resolution} for {model}")
        # 9:16 everywhere; 16:9 only on MiniMax-H3 (owner 2026-12-02 landscape support, fixed per series by
        # lines/nalu/runtime/tools/nalu_video_model.py)
        if aspect_ratio != "9:16" and not (aspect_ratio == "16:9" and model == "MiniMax-H3"):
            raise ValueError(f"{unit_id} must remain vertical 9:16")
        prompt_specs = [row.get("prompt_spec") or {} for row in shots]
        for spec in prompt_specs:
            cast = spec.get("cast") or []
            seen_cast = set()
            deduped_cast = []
            for member in cast:
                key = str(member.get("character_id") or member.get("character") or "")
                if key and key in seen_cast:
                    continue
                if key:
                    seen_cast.add(key)
                deduped_cast.append(member)
            spec["cast"] = deduped_cast
            raw_dialogue = str(spec.get("dialogue") or "")
            if "：" in raw_dialogue:
                speaker, _, utterance = raw_dialogue.partition("：")
                role = spec.get("role_semantic_disambiguation") or {}
                speaker_id = str(role.get("dialogue_speaker_id") or "")
                canonical = next((str(m.get("character")) for m in deduped_cast
                                  if speaker_id and str(m.get("character_id") or "") == speaker_id), "")
                if canonical and speaker.strip() != canonical:
                    spec["dialogue"] = f"{canonical}：{utterance}"
            performance = spec.get("performance") or {}
            actor_performance = performance.get("actor_performance")
            if isinstance(actor_performance, dict):
                allowed_names = {str(m.get("character") or "") for m in deduped_cast}
                performance["actor_performance"] = {
                    name: row for name, row in actor_performance.items() if name in allowed_names
                }
                spec["performance"] = performance
        # V4 carries human-authored entry/exit evidence without legacy machine
        # codes.  Derive deterministic opaque endpoint codes from the exact
        # prose (no semantic guessing) so the shared motion gate can bind the
        # two endpoints while preserving the authored text.
        import hashlib as _hashlib
        for spec in prompt_specs:
            action = spec.get("action") or {}
            evidence = action.get("state_delta_evidence") or {}
            for dimension, row in evidence.items():
                if isinstance(row, dict):
                    for side in ("entry", "exit"):
                        if row.get(side) and not row.get(f"{side}_code"):
                            row[f"{side}_code"] = f"{dimension}_{_hashlib.sha256(str(row[side]).encode('utf-8')).hexdigest()[:12]}"
            # Some v4 authored role rows name a dialogue listener but omit a
            # state/presence row because that listener is not provider-visible.
            # Make the omission explicit and deterministic; never infer a
            # pose, location, or visual identity for the hidden listener.
            role = spec.get("role_semantic_disambiguation") or {}
            listener_id = str(role.get("dialogue_listener_id") or "").strip()
            listener_name = str(role.get("dialogue_listener") or "").strip()
            if listener_id and listener_id not in (role.get("entity_states") or {}):
                states = dict(role.get("entity_states") or {})
                states[listener_id] = "听者保持承接状态，不代说，不改变出入画状态"
                role["entity_states"] = states
            if listener_id and listener_id not in (role.get("entity_presence") or {}):
                presence = dict(role.get("entity_presence") or {})
                presence[listener_id] = "OFFSCREEN_VOICE_ONLY"
                role["entity_presence"] = presence
            if listener_name and listener_id:
                role.setdefault("listener_state_authority", "V4_ADAPTER_EXPLICIT_OFFSCREEN_LISTENER_STATE")
        for shot, prompt_spec in zip(shots, prompt_specs):
            validate_grouped_beat_contract(prompt_spec, source_id=str(shot["shot_id"]))
        per_shot_camera = unit.get('camera_scope_policy') == 'PER_SHOT_EXPLICIT'
        camera_plan = validate_camera_plan(
            prompt_specs[0].get('camera_plan') if per_shot_camera else unit.get('camera_plan'),
            source_id=unit_id)
        if per_shot_camera:
            prompt_specs = deepcopy(prompt_specs)
            for shot, spec in zip(shots, prompt_specs):
                spec['shot_id'] = shot['shot_id']
        transition_contract = unit.get("transition_contract")
        if planning_only:
            semantic_contract = {**(anchor.get("start_frame_semantic_contract") or {}),
                                 "planning_only": True,
                                 "planning_note": "unverified in planning compile; exact-SHA evidence is checked at the strict compile"}
        else:
            # START_FRAME_RESOLVES_TO_ADMITTED_KEYFRAME_V1: a start frame the S6 rebuild re-pointed to an admitted
            # keyframe of an earlier / in-unit shot is verified against that shot (its spec and mapped space, as its
            # start-frame contract records them), not against the unit's own first shot it was never drawn for
            fallback_row = shot_by_id.get(str((anchor.get("start_keyframe_fallback") or {}).get("fallback_shot_id") or ""))
            semantic_contract = validate_start_anchor_semantics(
                anchor.get("start_frame_semantic_contract"),
                unit_id=unit_id,
                first_reference=references[0],
                first_prompt_spec=(fallback_row.get("prompt_spec") or prompt_specs[0]) if fallback_row else prompt_specs[0],
                camera_plan=camera_plan,
                required_space_anchors=(anchor.get("required_start_space_anchors") or []) if fallback_row else
                (transition_contract or {}).get("anchor_semantic_requirements", {}).get(
                    "target_space_anchors", anchor.get("required_start_space_anchors") or []
                ),
                root=ROOT,
            )
        opening_contract = unit.get("opening_anchor_contract") or anchor.get("opening_anchor_contract")
        event_decision = unit.get("event_boundary_decision") or anchor.get("event_boundary_decision")
        # The v4 anchor planner records the predecessor as provenance even for
        # a NEW_EVENT_ANCHOR.  The paid opening gate intentionally requires a
        # new-event opening to have no predecessor source.  Preserve the
        # decision, but normalize only the provider-facing opening contract and
        # retain an auditable note instead of changing authored story data.
        if isinstance(opening_contract, dict) and isinstance(event_decision, dict):
            if (event_decision.get("boundary_class") == "NEW_EVENT_ANCHOR"
                    and opening_contract.get("source") == "NEW_EVENT_GENERATED_KEYFRAME"
                    and opening_contract.get("previous_unit_id")):
                opening_contract = deepcopy(opening_contract)
                opening_contract["previous_unit_id"] = None
                opening_contract["normalization"] = "V4_NEW_EVENT_PREDECESSOR_PROVENANCE_NOT_PROVIDER_SOURCE"
        # A policy declared on an authored prompt spec is a declaration for the unit that carries
        # it. The combat-exchange gate and the fight accounting both read the policy off the unit,
        # so a declaration that stops at the spec reaches neither (K168).
        exchange_policy = next((str(spec.get("combat_exchange_policy") or "").strip()
                                for spec in prompt_specs
                                if str(spec.get("combat_exchange_policy") or "").strip()), "")
        # Same rule for the wuxia profile signals (tools/wuxia_combat_profile_selector reads them off
        # the unit): a writer who declares weapon_type=UNKNOWN on a unit's prompt spec is opting that
        # unit out of the inferred PRIMARY_ACTION profile (E15 VU-017: a thrown spear and a dodge got
        # a "spear thrust parried by a short blade" cue that nothing in the unit performs).
        wuxia_signals = next((spec.get("wuxia_combat_profile_signals") for spec in prompt_specs
                              if isinstance(spec.get("wuxia_combat_profile_signals"), dict)), None)
        compiled_unit = {
            "unit_id": unit_id,
            "scene_id": unit["scene_id"],
            # English-dialogue episodes only; zh units stay byte-identical (absent == "zh")
            **({"dialogue_language": dialogue_language} if dialogue_language != "zh" else {}),
            "duration_seconds": unit["duration_seconds"],
            # Optional duration authority declared by the grouping plan (integer provider slot over a
            # half-second editorial sum): pass through so stage-4.4 and the paid-boundary recompile
            # build the same execution plan.  Absent -> unchanged behaviour (content = source spans,
            # tail handle 0.25).
            **({"authorized_content_seconds": unit["authorized_content_seconds"]}
               if unit.get("authorized_content_seconds") is not None else {}),
            **({"authorized_tail_handle_seconds": unit["authorized_tail_handle_seconds"]}
               if unit.get("authorized_tail_handle_seconds") is not None else {}),
            "model": model,
            "resolution": resolution,
            "aspect_ratio": aspect_ratio,
            "editorial_shot_ids": unit["editorial_shot_ids"],
            "narrative_beat": unit["narrative_beat"],
            "reference_images": references,
            # The production contract deliberately exposes one route. Reference count no
            # longer creates separate I2V/Omni admission gates for the operator.
            "reference_transport_strategy": "STANDARD_MULTI_REFERENCE",
            "source_reference_transport_strategy": source_transport or None,
            "semantic_reference_coverage_gate": anchor.get("semantic_reference_coverage_gate"),
            "ordered_prompt_specs": prompt_specs,
            "wardrobe_contract": wardrobe_rows_for_cast(
                {"unit_id": unit_id, "ordered_prompt_specs": prompt_specs},
                grouping.get("wardrobe_bible") or {},
            ),
            "camera_plan": {} if per_shot_camera else camera_plan,
            **({'camera_scope_policy': 'PER_SHOT_EXPLICIT', 'camera_time_coordinate': 'EPISODE'}
               if per_shot_camera else {}),
            **({"combat_exchange_policy": exchange_policy} if exchange_policy else {}),
            **({"wuxia_combat_profile_signals": wuxia_signals} if wuxia_signals else {}),
            "transition_contract": transition_contract,
            "internal_transition_contracts": unit.get("internal_transition_contracts") or [],
            # Keep the authoritative continuity ledgers in the compiled unit.
            # The paid submitter validates these machine-contract fields; they
            # must not be reduced to prompt prose or dropped at stage 4.4.
            "persistent_state_contract": unit.get("persistent_state_contract"),
            "shot_state_contracts": unit.get("shot_state_contracts") or [],
            "event_boundary_decision": event_decision,
            "opening_anchor_contract": opening_contract,
            "start_frame_semantic_contract": semantic_contract,
            "combat_choreography_contract": unit.get("combat_choreography_contract"),
            "combat_action_library_binding": unit.get("combat_action_library_binding"),
            "native_audio_contract": "SAME_VIDEO_TASK_NATIVE_DIALOGUE_AMBIENCE_FOLEY_ACTION_SOUND",
            "submission_status": ("PLANNED_PROMPT_NOT_ADMISSION" if planning_only
                                  else "NOT_AUTHORIZED_UNTIL_REGISTERED_GROUPED_PREFLIGHT_PASS"),
            "paid_attempt": 0,
            "remote_task_id": None,
        }
        if str(unit.get("h3_unit_model") or "") == "SCENE_CHUNK" and isinstance(unit.get("scene_chunk"), dict):
            # SCENE_CHUNK (tools/h3_scene_chunk.py): the multi-shot, multi-speaker chunk plan reaches the renderer
            compiled_unit["h3_unit_model"] = "SCENE_CHUNK"
            compiled_unit["scene_chunk"] = deepcopy(unit["scene_chunk"])
        if visual_culture_contract:
            compiled_unit["visual_culture_contract"] = dict(visual_culture_contract)
        if character_entities:
            compiled_unit["character_entities"] = list(character_entities)
        # v4 video units need an explicit provider-visible scope.  Earlier
        # compiles relied on the provider reading the episode contract directly,
        # which is forbidden for E56+ and caused a late preflight failure.
        visible_character_ids = [str(member.get("character_id") or member.get("character") or "")
                                 for spec in prompt_specs for member in (spec.get("cast") or [])
                                 if str(member.get("character_id") or member.get("character") or "")]
        # A carded living being (kind CREATURE/ANIMAL, stamped only on CAMERA_GRAMMAR_V1 contracts) is a visible
        # living entity: count it, or the population clause says "0 living entities" over a shot of the fox.
        visible_character_ids += [str(prop.get("prop_id") or "")
                                  for spec in prompt_specs for prop in (spec.get("props") or [])
                                  if str(prop.get("kind") or "").upper() in {"CREATURE", "ANIMAL"}
                                  and str(prop.get("prop_id") or "")]
        visible_prop_ids = [str(prop.get("prop_id") or prop.get("prop") or "")
                            for spec in prompt_specs for prop in (spec.get("props") or [])
                            if str(prop.get("prop_id") or prop.get("prop") or "")]
        scene_domain = str((visual_culture_contract or {}).get("provider_scene_domain") or "REALITY_NORTHERN_SONG")
        first_space = (prompt_specs[0].get("space") or {}) if prompt_specs else {}
        compiled_unit["provider_scope_projection"] = build_provider_scope_projection(
            visible_character_ids=list(dict.fromkeys(visible_character_ids)),
            visible_prop_ids=list(dict.fromkeys(visible_prop_ids)),
            episode_character_catalog=list(character_entities or []),
            episode_prop_catalog=[],
            reference_images=references,
            scene_domain=scene_domain,
            location_ids=[str(first_space.get("location") or "")] if first_space.get("location") else [],
            environment_terms=[], sound_terms=[],
        )
        if model == "MiniMax-H3":
            # h3_crossmodal_speaker_gate: each speaker -> SUBJECT_n of its identity reference
            names_by_id: dict[str, set[str]] = {}
            for row in character_entities or []:
                cid = str(row.get("character_id") or row.get("entity_id") or "")
                names_by_id.setdefault(cid, set()).update(
                    str(v).strip() for v in [row.get("canonical_name"), *(row.get("aliases") or [])] if v)
            for spec in prompt_specs:
                for member in spec.get("cast") or []:
                    cid = str(member.get("character_id") or "")
                    if cid and member.get("character"):
                        names_by_id.setdefault(cid, set()).add(str(member["character"]).strip())
            token_map: dict[str, str] = {}
            for subject_index, row in enumerate(
                    compiled_unit["provider_scope_projection"].get("reference_identity_bindings") or [], 1):
                for name in sorted(names_by_id.get(str(row.get("entity_id") or ""), set())) or []:
                    token_map.setdefault(name, f"SUBJECT_{subject_index}")
            compiled_unit["provider_entity_token_map"] = token_map
        # Authored continuity/state text may mention a prior-shot character
        # without putting that person in the current visual cast.  Such a
        # referent is not a provider-visible entity; remove only those
        # namespace collisions from the negative alias list while retaining
        # the exclusive visible-cast contract.
        projection = compiled_unit["provider_scope_projection"]
        continuity_text = json.dumps(
            {"prompt_specs": prompt_specs,
             "transition": transition_contract,
             "outgoing_transition": unit.get("outgoing_transition_contract"),
             "internal": unit.get("internal_transition_contracts") or [],
             "state": semantic_contract}, ensure_ascii=False,
        )
        projection["absent_episode_entities"] = [
            row for row in projection.get("absent_episode_entities") or []
            if not any(
                term and term in continuity_text
                for term in row.get("forbidden_positive_terms") or []
            )
        ]
        attach_speaker_voice_contract(compiled_unit, grouping.get("voice_bible") or {})
        enrich_unit_contract(compiled_unit)
        if model == "seedance-2.0-pro":
            compiled_unit["background_ecology_contract"] = build_background_ecology_contract(compiled_unit)
            compiled_unit["weather_visibility_contract"] = build_weather_visibility_contract(compiled_unit)
            ecology_weather_report = validate_sd2_ecology_and_weather(compiled_unit)
            if ecology_weather_report["status"] != "PASS":
                raise ValueError(";".join(ecology_weather_report["failures"]))
        compiled_unit["internal_transition_contracts"] = validate_internal_transition_sequence(compiled_unit)
        wardrobe_report = validate_wardrobe_contract(compiled_unit, source_id=unit_id)
        if wardrobe_report["status"] != "PASS":
            raise ValueError(";".join(wardrobe_report["failures"]))
        try:
            compiled_unit["dialogue_cut_safety"] = compile_dialogue_windows(compiled_unit)
        except ValueError as dialogue_error:
            # V4 editorial shots may be split into very short beat slots.  Do
            # not truncate or duplicate speech: first apply the authored
            # faster-delivery allowance (5.8 Chinese chars/sec, within the
            # production line's +20% speech-speed rule) and re-evaluate the
            # same immutable dialogue text.  If it still cannot fit, retain
            # the hard failure.
            adjusted = False
            # English dialogue: the same +20% / dense-beat allowances on words per second
            # (2.7 wps default -> 3.3 -> 4.0); Chinese keeps 5.8 / 7.2 cps exactly as before.
            # Japanese characters / Korean syllables / Spanish words: the same 1.38x / 1.71x of the lang_profile rate
            # (6.0 / 5.0 / 2.9).
            rate_key, fit_rate, dense_rate = (
                ("english_words_per_second", 3.3, 4.0) if dialogue_language == "en"
                else ("speech_units_per_second", 8.3, 10.3) if dialogue_language == "ja"
                else ("speech_units_per_second", 6.9, 8.6) if dialogue_language == "ko"
                # Spanish words: 1.38x / 1.71x of the lang_profile 2.9 words/s
                else ("speech_units_per_second", 4.0, 5.0) if dialogue_language == "es"
                else ("chinese_characters_per_second", 5.8, 7.2))
            for spec in compiled_unit.get("ordered_prompt_specs") or []:
                delivery = spec.get("dialogue_delivery") or {}
                if spec.get("dialogue") and float(delivery.get(rate_key) or 0) < fit_rate:
                    delivery[rate_key] = fit_rate
                    delivery["basis"] = str(delivery.get("basis") or "") + ";fit-safe +20% delivery allowance"
                    spec["dialogue_delivery"] = delivery
                    adjusted = True
            if adjusted:
                try:
                    compiled_unit["dialogue_cut_safety"] = compile_dialogue_windows(compiled_unit)
                    compiled_unit["dialogue_speed_adjustment"] = "FIT_SAFE_AUTHORED_PLUS_20_PERCENT"
                except ValueError:
                    # A second check is needed for short authored beats whose
                    # quarter-second safety pad still cannot fit at 5.8 cps.
                    # Use a compact delivery allowance for unusually dense
                    # authored beats while preserving the full immutable text;
                    # never truncate or duplicate the dialogue.
                    for spec in compiled_unit.get("ordered_prompt_specs") or []:
                        if spec.get("dialogue"):
                            delivery = spec.setdefault("dialogue_delivery", {})
                            delivery[rate_key] = max(
                                float(delivery.get(rate_key) or 0), dense_rate
                            )
                            delivery["basis"] = str(delivery.get("basis") or "") + ";fit-safe dense-beat delivery allowance"
                    compiled_unit["dialogue_cut_safety"] = compile_dialogue_windows(compiled_unit)
                    compiled_unit["dialogue_speed_adjustment"] = "FIT_SAFE_AUTHORED_PLUS_20_PERCENT_CEILING"
            else:
                raise
        pose_anchor_report = evaluate_pose_anchors(compiled_unit)
        if pose_anchor_report["status"] != "PASS":
            raise ValueError(";".join(pose_anchor_report["failures"]))
        compiled_unit["pose_transition_anchor_gate"] = pose_anchor_report
        units.append(compiled_unit)
    # COMBAT_EXCHANGE_V1 (Roger 2026-11-05): each unit was already judged alone at plan compile;
    # that cannot see a fight's total. Add each fight up across its units — the exchange count and
    # either-side initiative — so a two-unit fight of one exchange each, or an episode of single
    # blows, fails here (still before any paid POST).
    # A rolling-wave compile holds only the units that are ready to post (E15 2026-11-07: the four re-render
    # units carried 2 of the 傅恩涛 bout's 5 exchanges and the gate failed a fight the full plan passes).
    # ``fight_scope`` = (full grouping plan, full anchor plan): the bout is added up over a planning-only
    # compile of the whole episode, so a wave is judged against the fight it belongs to, never its slice.
    _fight_units = units
    _fight_scope_note = None
    if fight_scope is not None and units:
        _scope_grouping, _scope_anchors = fight_scope
        _scope = compile_manifest(_scope_grouping, _scope_anchors, editorial, planning_only=True,
                                  visual_culture_contract=visual_culture_contract,
                                  character_entities=character_entities, dialogue_language=dialogue_language)
        _fight_units = list(_scope.get("units") or [])
        _fight_scope_note = {"scope": "FULL_GROUPING_PLAN_PLANNING_COMPILE",
                             "scope_unit_count": len(_fight_units), "compiled_unit_count": len(units)}
    _exchange_fights = _evaluate_combat_fights(_fight_units) if _fight_units else []
    for _fight in _exchange_fights:
        if _fight["status"] == "FAIL":
            raise ValueError(";".join(_fight["failures"]))
    planned_count = grouping.get("planned_video_unit_count")
    partial_ready = (
        ".partial_ready." in str(grouping.get("schema") or "")
        or "READY_24_OF_27" in str(grouping.get("source_grouping_plan") or "")
        or (planned_count is not None and int(grouping.get("video_unit_count") or 0) < int(planned_count))
    )
    if partial_ready:
        segments: list[list[dict[str, Any]]] = []
        current: list[dict[str, Any]] = []
        previous_number: int | None = None
        for row in units:
            try:
                number = int(str(row["unit_id"]).rsplit("-", 1)[1])
            except (IndexError, ValueError):
                number = None
            if current and (number is None or previous_number is None or number != previous_number + 1):
                segments.append(current)
                current = []
            current.append(row)
            previous_number = number
        if current:
            segments.append(current)
        for segment in segments:
            validate_camera_sequence(segment)
        # A partial-ready manifest can contain a real ordinal gap (for example
        # VU005 -> VU009 while VU006-008 still await keyframes).  Such rows are
        # not editorially adjacent and must never be validated or rewritten as
        # a synthetic boundary.  Validate each real contiguous segment on a
        # copy, then preserve every unit's canonical inbound boundary so the
        # final full compile can still close it when the missing unit arrives.
        for segment in segments:
            validation_segment = deepcopy(segment)
            validation_segment[0]["transition_contract"] = None
            validate_transition_sequence(validation_segment, require_prompt_specs=True)
        authored_outgoing = {str(u.get("unit_id")): u.get("outgoing_transition_contract")
                             for u in grouping.get("units") or []}
        for index, row in enumerate(units):
            row["incoming_transition_contract"] = row.get("transition_contract")
            next_row = units[index + 1] if index + 1 < len(units) else None
            try:
                current_number = int(str(row["unit_id"]).rsplit("-", 1)[1])
                next_number = int(str(next_row["unit_id"]).rsplit("-", 1)[1]) if next_row else None
            except (IndexError, ValueError):
                current_number = next_number = None
            # nalu e15 (2026-09-13): a partial-ready wave is non-contiguous, but every unit
            # still carries the DIRECTOR-AUTHORED outgoing boundary of the full grouping plan.
            # Keep it when it names the canonical successor (number + 1) so the wave's final
            # prompt renders the same 结尾交棒 hand-off as the batch-approved planned prompt;
            # only a unit with no authored successor boundary falls back to the list neighbour.
            authored = row.get("outgoing_transition_contract") or authored_outgoing.get(str(row.get("unit_id")))
            try:
                authored_to = int(str((authored or {}).get("to_unit_id") or "").rsplit("-", 1)[1])
            except (IndexError, ValueError):
                authored_to = None
            if authored and current_number is not None and authored_to == current_number + 1:
                row["outgoing_transition_contract"] = authored
                continue
            row["outgoing_transition_contract"] = (
                next_row.get("transition_contract")
                if next_row is not None and next_number == current_number + 1
                else None
            )
    else:
        validate_camera_sequence(units)
        validate_transition_sequence(units, require_prompt_specs=True)
    if len(units) != int(grouping.get("video_unit_count", -1)):
        raise ValueError("compiled unit count mismatch")
    runtime = round(sum(float(row["duration_seconds"]) for row in units), 6)
    if runtime != round(float(grouping.get("runtime_seconds", -1)), 6):
        raise ValueError("compiled runtime mismatch")
    return {
        "schema": "qingshan.grouped_seedance_manifest.v3_transition_and_anchor_semantics",
        "planning_only": planning_only,
        "episode": grouping.get("episode"),
        "video_unit_count": len(units),
        "runtime_seconds": runtime,
        "grouping_plan_sha256": None,
        "anchor_plan_sha256": None,
        "editorial_seedance_manifest_sha256": None,
        "units": units,
        **({"combat_exchange_fight_scope": _fight_scope_note} if _fight_scope_note else {}),
    }


def grouping_episode(args: Any) -> str | None:
    try:
        return str(json.loads(args.grouping_plan.read_text(encoding="utf-8")).get("episode") or "") or None
    except (OSError, ValueError, AttributeError):
        return None


def stamp_bili_v1_units(units: list[dict[str, Any]], generation_payload: Any, *, episode: str | None) -> bool:
    """BILI_V1 (craft_profile.py; contract -> brief -> runtime qingshan.json): stamp ``craft_profile`` on every H3
    unit and ``h3_prompt_style: DIRECTOR_PROMPT_V2`` where none is declared, plus ``h3_prompt_format`` (the contract's,
    else OFFICIAL_REF_V1; tools/h3_official_ref_prompt.py).  LEGACY: nothing changes.  Never raises."""
    try:
        try:
            from tools import craft_profile as _cp
        except ModuleNotFoundError:
            import craft_profile as _cp  # type: ignore
        if not _cp.is_bili_v1(generation_payload if isinstance(generation_payload, dict) else None, episode=episode):
            return False
        try:
            from tools import h3_official_ref_prompt as _official
        except ModuleNotFoundError:
            import h3_official_ref_prompt as _official  # type: ignore
    except Exception:  # noqa: BLE001 - an unreadable profile is LEGACY
        return False
    for unit in units:
        if str(unit.get("model") or "") == "MiniMax-H3":
            unit["craft_profile"] = "BILI_V1"
            unit.setdefault("h3_prompt_style", "DIRECTOR_PROMPT_V2")
            # OFFICIAL_REF_V1: MiniMax's six-section reference format; the contract's h3_prompt_format=DIRECTOR_V2
            # keeps the previous V2 text (tools/h3_official_ref_prompt.py)
            unit.setdefault("h3_prompt_format", _official.stamp_format(
                generation_payload if isinstance(generation_payload, dict) else None))
    return True


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--grouping-plan", type=Path, required=True)
    parser.add_argument("--anchor-plan", type=Path, required=True)
    parser.add_argument("--editorial-seedance-manifest", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--prompt-dir", type=Path)
    parser.add_argument("--scene-authority", type=Path)
    parser.add_argument("--complete-prompt-manifest", type=Path)
    parser.add_argument("--action-density-report", type=Path)
    parser.add_argument("--dialogue-manifest", type=Path)
    parser.add_argument("--failure-memory", type=Path)
    parser.add_argument("--first-pass-policy", type=Path)
    parser.add_argument("--batch-config", type=Path)
    parser.add_argument("--beat-sheet", type=Path)
    parser.add_argument("--script-readiness-report", type=Path)
    parser.add_argument("--script-density-source", type=Path)
    parser.add_argument("--script-density-report", type=Path)
    parser.add_argument("--directing-script", type=Path)
    parser.add_argument("--generation-contract", type=Path)
    parser.add_argument("--supervisor-report", type=Path)
    parser.add_argument("--fight-scope-grouping-plan", type=Path,
                        help="full grouping plan the COMBAT_EXCHANGE_V1 fight accounting is judged over when "
                             "--grouping-plan is a rolling wave (a slice of a fight is not the fight)")
    parser.add_argument("--fight-scope-anchor-plan", type=Path,
                        help="anchor plan matching --fight-scope-grouping-plan (planning-only compile)")
    parser.add_argument("--planning-only", action="store_true",
                        help="nalu e13: compile unit contracts and PLANNED provider prompts before keyframes exist "
                             "(compile_model_prompt preproduction_only=True); never an admission")
    parser.add_argument("--final-prompt-dir", type=Path,
                        help="nalu e13b: after a STRICT compile, write <unit_id>.txt final provider prompts here "
                             "(compile_model_prompt default strict mode) and a <out>.final_prompts.json index; "
                             "for lines that do not carry the full grouped-preflight artifact set")
    parser.add_argument("--h3-english-contracts", type=Path,
                        default=Path(os.environ["QINGSHAN_H3_ENGLISH_CONTRACTS"])
                        if os.environ.get("QINGSHAN_H3_ENGLISH_CONTRACTS") else None,
                        help="answers file of per-unit English contracts for MiniMax-H3 units "
                             "(tools/h3_english_contract_io.py); missing/stale units are written to "
                             "<file>.REQUEST.json and the compile stops with H3_ENGLISH_CONTRACT_REQUIRED")
    parser.add_argument("--dialogue-language", choices=("zh", "en", "ja", "ko", "es"), default="zh",
                        help="episode dialogue language resolved by nalu_pipeline (default zh)")
    parser.add_argument("--render-style", choices=("live_action", "anime"), default=None,
                        help="series render style resolved by the line (lines/nalu/runtime/tools/render_style.py); "
                             "anime is stamped onto every unit's visual_culture_contract.render_style")
    parser.add_argument("--anime-look", default=None,
                        help="anime-family look (jp_tv_anime | us_tv_cartoon, render_style.LOOKS) stamped with "
                             "--render-style anime; default: the contract's own anime_look, else the runtime "
                             "brief / qingshan.json; jp_tv_anime leaves the unit unstamped (byte-identical)")
    parser.add_argument("--planned-prompt-dir", type=Path,
                        help="with --planning-only: write <unit_id>.txt planned prompts here and a "
                             "<out>.planned_prompts.json index next to --out")
    args = parser.parse_args()
    vc = None
    character_entities = None
    contract_episode = None
    if args.generation_contract and args.generation_contract.is_file():
        try:
            generation_payload = json.loads(args.generation_contract.read_text(encoding="utf-8"))
            vc = generation_payload.get("visual_culture_contract")
            contract_episode = str(generation_payload.get("episode") or "") or None
            character_entities = generation_payload.get("character_entities") or []
        except (OSError, ValueError):
            vc = None
    if isinstance(vc, dict):
        vc = {**vc, "schema": "qingshan.visual_culture_contract.v1", "status": "LOCKED",
              "decision_owner": vc.get("decision_owner") or "WRITER_DIRECTOR",
              "source_ref": vc.get("source_ref") or "E59_GENERATION_CONTRACT_v1.json#visual_culture_contract",
              "forbidden_influences": list(dict.fromkeys(list(vc.get("forbidden_influences") or []) + ["欧洲中世纪骑士", "西式板甲", "黑金奇幻"]))}
    if isinstance(vc, dict) and args.render_style == "anime":
        vc = {**vc, "render_style": "anime"}  # every compiled unit carries it (H3 renders read the unit)
        try:
            from tools import render_style as _rs  # noqa: PLC0415
        except ModuleNotFoundError:  # pragma: no cover - flat tools/ on sys.path
            import render_style as _rs  # type: ignore  # noqa: PLC0415
        # the anime-family look rides on the same stamp (only us_tv_cartoon adds a key)
        vc = _rs.stamp(vc, _rs.ANIME, _rs.look_of(args.anime_look, vc, episode=contract_episode))
    if bool(args.fight_scope_grouping_plan) != bool(args.fight_scope_anchor_plan):
        raise SystemExit("--fight-scope-grouping-plan and --fight-scope-anchor-plan must be given together")
    fight_scope = ((load(args.fight_scope_grouping_plan), load(args.fight_scope_anchor_plan))
                   if args.fight_scope_grouping_plan else None)
    result = compile_manifest(load(args.grouping_plan), load(args.anchor_plan), load(args.editorial_seedance_manifest),
                              planning_only=bool(args.planning_only), visual_culture_contract=vc,
                              character_entities=character_entities,
                              dialogue_language=args.dialogue_language, fight_scope=fight_scope)
    # Opt-in DIRECTOR_PROMPT_V2 H3 prompt style (generation contract top-level h3_prompt_style): stamp only
    # the H3 units of a contract that declares it; every other unit stays byte-identical (no field).
    if args.generation_contract and args.generation_contract.is_file():
        try:
            from tools.provider_scope_projection import H3_PROMPT_STYLE_FIELD, h3_prompt_style
        except ModuleNotFoundError:
            from provider_scope_projection import H3_PROMPT_STYLE_FIELD, h3_prompt_style
        declared_style = h3_prompt_style(generation_payload if isinstance(generation_payload, dict) else {})
        if declared_style:
            for compiled_unit in result.get("units") or []:
                if str(compiled_unit.get("model") or "") == "MiniMax-H3":
                    compiled_unit[H3_PROMPT_STYLE_FIELD] = declared_style
        # Opt-in Chinese provider-expert constraint sentences (top-level h3_constraint_language "zh"); absent
        # or "en" adds no field, so every other unit stays byte-identical.  The renderer honours it only on
        # CAMERA_GRAMMAR_V1 units.
        try:
            from tools.h3_provider_english_contract import H3_CONSTRAINT_LANGUAGE_FIELD, h3_constraint_language
        except ModuleNotFoundError:
            from h3_provider_english_contract import H3_CONSTRAINT_LANGUAGE_FIELD, h3_constraint_language
        if h3_constraint_language(generation_payload if isinstance(generation_payload, dict) else {}) == "zh":
            for compiled_unit in result.get("units") or []:
                if str(compiled_unit.get("model") or "") == "MiniMax-H3":
                    compiled_unit[H3_CONSTRAINT_LANGUAGE_FIELD] = "zh"
        # Declared camera lock (top-level h3_camera_lock "strict" | "standard"); absent adds no field.  The
        # renderer applies the strict lock by default on CAMERA_GRAMMAR_V1 single-take locked-camera units;
        # "standard" opts out, "strict" forces it.
        try:
            from tools.h3_provider_english_contract import H3_CAMERA_LOCK_FIELD, h3_camera_lock
        except ModuleNotFoundError:
            from h3_provider_english_contract import H3_CAMERA_LOCK_FIELD, h3_camera_lock
        declared_lock = h3_camera_lock(generation_payload if isinstance(generation_payload, dict) else {})
        if declared_lock:
            for compiled_unit in result.get("units") or []:
                if str(compiled_unit.get("model") or "") == "MiniMax-H3":
                    compiled_unit[H3_CAMERA_LOCK_FIELD] = declared_lock
        # BILI_V1 craft profile (CHANGE_SPEC WP4 item 3): the H3 units carry the profile (the renderers read the
        # unit) and default to DIRECTOR_PROMPT_V2.  LEGACY (the default) adds no field.
        stamp_bili_v1_units(result.get("units") or [], generation_payload, episode=grouping_episode(args))
    # The grouped unit is the source of truth for the transaction manifest.
    # Bind the authored audio profile here as well, so a later transaction
    # rebuild cannot silently lose the writer/director audio decision.
    if args.generation_contract and args.generation_contract.is_file():
        audio_binding = compile_audio_profile_binding(
            generation_payload, contract_path=args.generation_contract
        )
        for compiled_unit in result.get("units") or []:
            compiled_unit["generation_audio_profile_id"] = audio_binding["resolved_audio_profile_id"]
            compiled_unit["audio_profile_binding"] = dict(audio_binding)
    h3_units = [u for u in result.get("units") or [] if str(u.get("model") or "") == "MiniMax-H3"]
    if h3_units and (args.final_prompt_dir or args.planned_prompt_dir):
        try:
            from tools.h3_english_contract_io import bind_or_request
        except ModuleNotFoundError:
            from h3_english_contract_io import bind_or_request
        # one answers file per episode, shared by the planning and the final compile (same out dir)
        answers_path = args.h3_english_contracts or args.out.with_name(
            f"{str(result.get('episode') or args.out.name.split('_')[0])}_H3_ENGLISH_CONTRACTS.json")
        for unit in h3_units:
            unit["action_timeline"] = action_timeline(unit)
        pending = bind_or_request(h3_units, answers_path)
        if pending:
            raise SystemExit(
                f"H3_ENGLISH_CONTRACT_REQUIRED:{len(pending)}_units:"
                f"{answers_path.with_name(answers_path.stem + '.REQUEST.json')}")
    if not args.planning_only and args.final_prompt_dir:
        final_rows = compile_final_prompts(result["units"], args.final_prompt_dir)
        index_path = args.out.with_name(args.out.stem + ".final_prompts.json")
        index_path.write_text(json.dumps({"schema": "nalu.final_video_prompts.v1", "strict": True, "rows": final_rows},
                                         ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    if args.planning_only and args.planned_prompt_dir:
        try:
            from tools.video_prompt_compiler import compile_model_prompt, validate_model_prompt_for_model, compile_receipt
        except ModuleNotFoundError:
            from video_prompt_compiler import compile_model_prompt, validate_model_prompt_for_model, compile_receipt
        args.planned_prompt_dir.mkdir(parents=True, exist_ok=True)
        planned_rows = []
        for unit in result["units"]:
            unit["action_timeline"] = action_timeline(unit)
            density = validate_action_timeline(unit["action_timeline"], unit["duration_seconds"], source_id=unit["unit_id"])
            if density["status"] != "PASS":
                raise ValueError(";".join(density["failures"]))
            text = compile_model_prompt(unit, [], preproduction_only=True)
            prompt_path = args.planned_prompt_dir / f"{unit['unit_id']}.txt"
            prompt_path.write_text(text, encoding="utf-8")
            contract = validate_model_prompt_for_model(text, model=unit["model"], source_id=unit["unit_id"], unit=unit)
            planned_rows.append({"unit_id": unit["unit_id"], "path": str(prompt_path), "sha256": digest(prompt_path),
                                 "runes": len(text), "model_prompt_contract": contract,
                                 "compile_receipt": compile_receipt(unit["unit_id"])})
        index_path = args.out.with_name(args.out.stem + ".planned_prompts.json")
        args.out.parent.mkdir(parents=True, exist_ok=True)
        index_path.write_text(json.dumps({"schema": "nalu.planned_video_prompts.v1", "planning_only": True,
                                          "scope": "PLANNED_PROMPT_COMPILATION_NOT_MEDIA_ADMISSION",
                                          "rows": planned_rows}, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    result["grouping_plan_sha256"] = digest(args.grouping_plan)
    result["anchor_plan_sha256"] = digest(args.anchor_plan)
    result["editorial_seedance_manifest_sha256"] = digest(args.editorial_seedance_manifest)
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    extras = (
        args.prompt_dir, args.scene_authority, args.complete_prompt_manifest, args.action_density_report,
        args.dialogue_manifest, args.failure_memory, args.first_pass_policy, args.batch_config,
        args.beat_sheet, args.script_readiness_report, args.script_density_source, args.script_density_report,
        args.directing_script, args.generation_contract, args.supervisor_report,
    )
    if args.planning_only:
        # The generation contract is an input for v4 compatibility, not a
        # request to emit the full legacy grouped-preflight artifact bundle.
        extras = tuple(None for _ in extras)
    # The v4 runtime uses the strict final-prompt output path without the
    # legacy grouped-preflight artifact bundle.  Keep accepting that modern
    # invocation; only reject a genuinely partial legacy bundle.
    if any(extras) and not all(extras) and not args.final_prompt_dir:
        parser.error("all grouped preflight output arguments must be supplied together")
    if all(extras):
        write_preflight_artifacts(
            result, args.grouping_plan, args.prompt_dir, args.scene_authority,
            args.complete_prompt_manifest, args.action_density_report, args.dialogue_manifest,
            args.failure_memory, args.first_pass_policy, args.batch_config,
            args.beat_sheet, args.script_readiness_report, args.script_density_source, args.script_density_report,
            args.directing_script, args.generation_contract, args.supervisor_report,
        )
        args.out.write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps({"status": "PASS", "units": len(result["units"]), "runtime_seconds": result["runtime_seconds"], "out": str(args.out)}, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
