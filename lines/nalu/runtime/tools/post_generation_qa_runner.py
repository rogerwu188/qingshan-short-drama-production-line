#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""post_generation_qa_runner.py — D-6: the post-generation QA measurer.

``tools/post_generation_qa_scope_gate.py`` only CLASSIFIES which checks are
allowed after generation (12 technical, 5 basic-plot, 16 explicitly forbidden).
It measures nothing.  This runner performs the measurements, strictly inside
that scope:

  technical (all 12 allowed names, every one a real measurement)
    decode, duration, resolution, aspect_ratio, codec, audio_stream, av_sync,
    black_frame, freeze, corruption, frame_rate, sample_rate
      · ffprobe (streams + format) → decode / duration / resolution /
        aspect_ratio / codec / audio_stream / frame_rate / sample_rate /
        corruption
      · run_regression_ci.pure_black_frame_stats  → black_frame
        (ffmpeg blackframe=amount=95:threshold=32)
      · run_regression_ci.adjacent_motion_values + freeze_stats +
        static_hold_stats → freeze
      · tools/frame_cadence_audit.py            → frame_rate cadence evidence
      · tools/source_brightness_jump_audit.py   → recorded as supporting
        evidence under black_frame/freeze, never as a new check name (a name
        outside the allowed list would trip the scope gate)
      · tools/media_boundary_acceptance.py      → episode-level boundary
        acceptance across the downloaded units
    ASR dialogue presence
      · tools/source_video_dialogue_gate.py (faster-whisper) per unit, driven by
        runtime/configs/BASIC_DIALOGUE_QA_POLICY.json.  A homophone or
        orthographic variant is RECORDED as a machine adjudication and never
        rejected — see ``adjudicate_homophones``.

  basic plot (all 5 allowed names, and no sixth)
    episode_scene_correspondence, principal_character_presence,
    major_event_presence, major_dialogue_presence, chronological_unit_order
      · a ``post_gen_plot`` VLM review over an ffmpeg 2-fps contact sheet.

Forbidden checks are never computed and never named.  Note the trap: ``freeze``
is allowed but ``freeze_ratio`` is forbidden, and ``motion_energy`` /
``optical_flow`` are forbidden — the YAVG motion values the freeze measurement
needs are internal to it and are not surfaced as a check.

Output per unit: ADMIT / REJECT with reasons, plus a reroll request list in the
shape ``tools/reroll_cost_guard.py`` consumes (a ledger of ``events`` and one
guard invocation per rejected unit).

CLI
---
  scope        --episode EP                       (run the engine scope gate)
  contact-sheet --episode EP [--unit U]           (ffmpeg 2 fps sheets)
  technical    --episode EP [--unit U]            (deterministic measurers)
  run          --episode EP [--review <submitted post_gen_plot review>]
  status       --episode EP
"""

from __future__ import annotations

import argparse
import copy
import json
import math
import os
import re
import subprocess
import sys
import threading
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any, Callable, Iterable

sys.path.insert(0, str(Path(__file__).resolve().parent))

import nalu_policy_profile as _policy_profile  # noqa: E402
import lang_profile as _lang  # noqa: E402  zh/en/ja/ko dialogue-language profile

from nalu_qa_common import (  # noqa: E402
    DIALOGUE_QA_POLICY, ENGINE, REROLL_POLICY, REVIEWER_ID,
    REVIEW_METHOD, VENV, Expectations, QaPaths, engine_module, now, read_json,
    require_ffmpeg, require_ffprobe, sha256_file, write_json,
)

TOOL_ID = "post_generation_qa_runner.v1"
#: Incremental measurement (Roger 2026-10-29, K129): the three free measurers of a unit depend only on
#: the clip bytes, this tool's measurement code, the post-gen policy, the unit's expectations and the
#: voice cast.  A stored record whose fingerprint equals the current one is reused as-is; only new or
#: changed clips are measured.  The plot verdict (reviewer answers) is always recomputed from the review.
MEASUREMENT_VERSION = "postgen_measure.v1"


def _digest(value: Any) -> str:
    import hashlib as _hl
    return _hl.sha256(json.dumps(value, sort_keys=True, ensure_ascii=False, default=str).encode("utf-8")).hexdigest()


def measurement_fingerprint(media_sha256: str, expectations: dict[str, Any], *, language: str,
                            policy: dict[str, Any], pacing: dict[str, Any] | None,
                            voice_cast: dict[str, Any] | None) -> str:
    """Everything the free measurers read.  Any change here means re-measure."""
    subset = {k: expectations.get(k) for k in ("expected_dialogue", "duration_seconds", "editorial_shot_ids")}
    return _digest({"media_sha256": media_sha256, "tool": TOOL_ID, "measurement": MEASUREMENT_VERSION,
                    "language": language, "policy": policy, "pacing": pacing, "expectations": subset,
                    "voice_cast": voice_cast or None})


def reuse_measurement(record_path: Path, fingerprint: str) -> dict[str, Any] | None:
    """The measured dict a previous run stored for this exact fingerprint, or None (measure again)."""
    record = read_json(record_path, None) if record_path.is_file() else None
    if not isinstance(record, dict) or record.get("measurement_fingerprint") != fingerprint:
        return None
    sheet = (record.get("basic_plot_qa") or {}).get("contact_sheet") or {}
    if not sheet.get("path") or not Path(str(sheet["path"])).is_file():
        return None
    technical = record.get("technical_qa") or {}
    if not technical or "dialogue_qa" not in record:
        return None
    return {
        "media": Path(str(record["media_path"])), "media_sha256": record["media_sha256"],
        "technical": {"status": "PASS" if technical.get("status") == "TECHNICAL_PASS_CONTENT_UNREVIEWED" else "FAIL",
                      "checks": technical.get("checks") or {}, "supporting": technical.get("supporting_measurements") or {},
                      "failures": list(technical.get("failures") or [])},
        "dialogue": record["dialogue_qa"], "sheet": sheet, "speech_rate": record.get("speech_rate_qa") or {},
        "voice": record.get("voice_consistency_qa"),
        "reused_from": {"recorded_at": record.get("recorded_at"), "record": str(record_path)},
    }


#: Rejections where the model ignored a constraint that is already in the prompt.  Re-running the same
#: prompt is a fine-tune retry and never a remedy (Roger 2026-10-29): the request names the change the
#: reroll must carry, and the order of remedies before any paid action.
CONSTRAINT_IGNORED_CODES = ("BURNED_IN_SUBTITLE_TEXT", "ONSCREEN_TEXT", "EXTRA_VISIBLE_FIGURE",
                            "FACE_COUNT", "SECOND_FACE")


def required_prompt_change_for(reason: str) -> str | None:
    text = str(reason or "")
    if "SPEECH_RATE_UNDER_TARGET" in text:
        return "PERFORMANCE_INSTRUCTION_CHANGE (seq=29 规则 6：换表演指令，不许只改字/秒)"
    if "combat_execution:" in text:
        return ("UNIT_REDESIGN_REQUIRED (Roger 2026-11-07：打斗单元接触后两人静止超过 1 秒；按 "
                "docs/knowledge/FIGHT_DIRECTION_PLAYBOOK.md 重设计该单元的节拍与首帧，同一提示词不得重投)")
    if any(code in text for code in CONSTRAINT_IGNORED_CODES):
        return ("PROMPT_OR_DESIGN_CHANGE_REQUIRED (Roger 2026-10-29：约束已在提示词里、模型无视，同一提示词不得重投；"
                "先评估裁切/遮蔽后处理，再改构图或换模型，都不行才交线主决定)")
    return None

POSTGEN_PROFILES = ("WEAK", "STRICT")
PLOT_REVIEW_MODES = ("REQUIRED", "OPTIONAL")
DELIVERY_SAMPLE_RATE_HZ = 48000
#: Provider-native unit audio accepted at post-generation QA.  Giggle SD2 returns 44.1 kHz (nalu
#: D-18); another provider returns 32 kHz.  The delivery spec stays 48 kHz: S7 resamples every
#: unit (aresample=48000) — a valid native rate is never a reason for a paid reroll.
DEFAULT_ACCEPTED_UNIT_SAMPLE_RATES = (32000, 44100, 48000)


def resolve_postgen_policy(env: dict[str, str] | None = None) -> dict[str, Any]:
    """Effective post-generation QA policy from the environment; any invalid value raises.

    NALU_POSTGEN_QA_PROFILE          WEAK (default) | STRICT
    NALU_POSTGEN_PLOT_REVIEW         REQUIRED | OPTIONAL; default REQUIRED under STRICT, OPTIONAL
                                     under WEAK.  OPTIONAL records an absent plot review as
                                     NOT_VERIFIED — never PASS, never a blocker, never a reroll.
    NALU_POSTGEN_ACCEPTED_UNIT_SAMPLE_RATES  comma list of Hz (default 32000,44100,48000)
    """
    env = os.environ if env is None else env
    profile = str(env.get("NALU_POSTGEN_QA_PROFILE") or "WEAK").strip().upper()
    if profile not in POSTGEN_PROFILES:
        raise ValueError(f"NALU_POSTGEN_QA_PROFILE_INVALID:{profile}")
    plot = str(env.get("NALU_POSTGEN_PLOT_REVIEW") or "").strip().upper()
    plot_source = "EXPLICIT"
    if not plot:
        plot, plot_source = ("REQUIRED" if profile == "STRICT" else "OPTIONAL"), "PROFILE_DEFAULT"
    if plot not in PLOT_REVIEW_MODES:
        raise ValueError(f"NALU_POSTGEN_PLOT_REVIEW_INVALID:{plot}")
    raw = str(env.get("NALU_POSTGEN_ACCEPTED_UNIT_SAMPLE_RATES") or "").strip()
    rates_source = "EXPLICIT" if raw else "DEFAULT"
    rates: list[int] = []
    for token in (raw.split(",") if raw else [str(r) for r in DEFAULT_ACCEPTED_UNIT_SAMPLE_RATES]):
        token = token.strip()
        if not token.isdigit() or not 8000 <= int(token) <= 192000:
            raise ValueError(f"NALU_POSTGEN_ACCEPTED_UNIT_SAMPLE_RATES_INVALID:{token or 'EMPTY'}")
        rates.append(int(token))
    return {"profile": profile, "plot_review": plot, "plot_review_source": plot_source,
            "accepted_unit_sample_rates_hz": sorted(set(rates)),
            "accepted_unit_sample_rates_source": rates_source,
            "delivery_sample_rate_hz": DELIVERY_SAMPLE_RATE_HZ}


try:
    POSTGEN_POLICY: dict[str, Any] | None = resolve_postgen_policy()
    POSTGEN_POLICY_ERROR: str | None = None
except ValueError as _exc:  # refused at run/main entry, not at import (tests and helpers import this)
    POSTGEN_POLICY, POSTGEN_POLICY_ERROR = None, str(_exc)
POSTGEN_PROFILE = (POSTGEN_POLICY or {}).get("profile", "INVALID")

ALLOWED_TECHNICAL = ("decode", "duration", "resolution", "aspect_ratio", "codec",
                     "audio_stream", "av_sync", "black_frame", "freeze", "corruption",
                     "frame_rate", "sample_rate")
ALLOWED_BASIC_PLOT = ("episode_scene_correspondence", "principal_character_presence",
                      "major_event_presence", "major_dialogue_presence",
                      "chronological_unit_order",
                      # seq=19 (E04 review): contract-holds questions answered by the reviewer
                      "action_outcome_visible", "antagonist_motive_readable",
                      "new_entity_purpose_readable")
#: Roger 2026-11-07: the one measured fight check (COMBAT units only; FAIL -> writer redesign, never auto reroll)
ALLOWED_COMBAT = ("combat_execution",)
COMBAT_KINDS = {"COMBAT", "ACTION_COMBAT", "FIGHT", "COMBAT_IMPULSE", "COMBAT_EXCHANGE"}


def is_combat_unit(shot_ids: Iterable[str], shots: dict[str, Any]) -> bool:
    return any(str(((((shots.get(sid) or {}).get("prompt_spec") or {}).get("action") or {}).get("action_kind"))
                   or "").strip().upper() in COMBAT_KINDS for sid in shot_ids)


def combat_execution(media: Path, out_dir: Path, unit_id: str) -> dict[str, Any]:
    try:
        check = engine_module("combat_execution_check")
        result = check.measure(media)
    except Exception as exc:  # noqa: BLE001 - never a PASS when the measurer cannot run
        result = {"check": "combat_execution", "status": "NOT_MEASURED",
                  "reason": f"MEASURER_ERROR:{type(exc).__name__}", "on_fail": "PLOT_REVIEW_DECIDES"}
    write_json(out_dir / f"{unit_id}_combat_execution.json", result)
    return result


TARGET = {"width": 720, "height": 1280, "aspect_ratio": "9:16",
          "video_codec": {"h264", "hevc"}, "audio_sample_rate": DELIVERY_SAMPLE_RATE_HZ}
#: landscape 16:9 episodes (owner 2026-12-02): the delivery raster is transposed; everything else is TARGET's
TARGET_LANDSCAPE = {**TARGET, "width": 1280, "height": 720, "aspect_ratio": "16:9"}


def target_for(aspect: str | None) -> dict[str, Any]:
    return TARGET_LANDSCAPE if aspect == "16:9" else TARGET
ACCEPTED_UNIT_SAMPLE_RATES = set((POSTGEN_POLICY or {}).get("accepted_unit_sample_rates_hz")
                                 or DEFAULT_ACCEPTED_UNIT_SAMPLE_RATES)


def sample_rate_verdict(measured_hz: int, accepted: set[int] | None = None) -> str:
    """PASS only for a decoded, provider-native accepted rate; 0 (missing/undecodable) or any
    other value FAILs.  The delivery rate is not required here — S7 resamples to it."""
    accepted = ACCEPTED_UNIT_SAMPLE_RATES if accepted is None else accepted
    return "PASS" if measured_hz > 0 and measured_hz in accepted else "FAIL"


def missing_plot_review_checks(policy: dict[str, Any]) -> tuple[dict[str, Any], list[str], str]:
    """(checks, failures, status) for a unit with no plot review under ``policy``."""
    if policy["plot_review"] == "REQUIRED":
        return ({name: {"check": name, "status": "REVIEW_REQUIRED"} for name in ALLOWED_BASIC_PLOT},
                ["BASIC_PLOT_VLM_REVIEW_REQUIRED"], "REVIEW_REQUIRED")
    return ({name: {"check": name, "status": "NOT_VERIFIED",
                    "reason": "PLOT_REVIEW_NOT_RUN_UNDER_OPTIONAL_POLICY"} for name in ALLOWED_BASIC_PLOT},
            [], "NOT_VERIFIED")
#: whisper hallucinations on non-speech audio (wind, room tone) — well-known boilerplate
#: strings the model emits when there is no speech; never treated as Mandarin dialogue
ASR_HALLUCINATION_PATTERNS = ("字幕", "by索", "索兰娅", "独播", "YoYo", "Television",
                              "Exclusive", "订阅", "点赞", "转发", "明镜", "Amara",
                              "subtitle", "谢谢观看", "请不吝",
                              # whisper's song-credit boilerplate on music/ambience (lab 化缘 E01-VU-008: 「詞曲 李宗盛」)
                              "词曲", "詞曲", "作词", "作詞", "李宗盛")
DURATION_TOLERANCE_SECONDS = 0.35
#: MiniMax-H3 returns clips somewhat longer than requested (400334 《画皮》 E01, 2026-10-16: twelve 4 s units
#: came back 4.459 s, all FAIL at +-0.35 s, and the failed-unit redesign has no paid route).  For an H3 raster
#: (768-wide portrait) an overrun up to this much is accepted; an underrun keeps the normal tolerance.
H3_DURATION_OVERRUN_SECONDS = 0.6
#: MiniMax-H3 native rasters per resolution (owner 2026-11-12: 480p from each device's next episode).
#: 768p was delivered as 768x1344 (E02, 2026-10-14); older builders assumed 768x1366.  No source states the
#: exact 480p raster, so 480p is accepted as a portrait frame whose short edge is 480 +- this tolerance and
#: whose height/width is 9:16-ish (the 768p deliveries span 1.75..1.78); the observed raster is recorded.
H3_SHORT_EDGE_TOLERANCE_PX = 16
H3_PORTRAIT_RATIO_RANGE = (1.70, 1.80)


def h3_native_raster(width: int, height: int, resolution: str | None = None, aspect: str | None = None) -> bool:
    """True for MiniMax-H3's native output at ``resolution`` (``None``: either 480p or 768p).

    ``aspect`` "16:9" (landscape episode, 2026-12-02): the same rasters transposed (1344x768; 480p label probed
    1344x768 too, accepted through :func:`h3_delivered_above_episode`)."""
    if resolution not in (None, "480p", "768p"):
        return False
    if aspect == "16:9":
        width, height = height, width
    if resolution in (None, "768p") and width == 768 and 1336 <= height <= 1374:
        return True
    if resolution in (None, "480p") and width > 0 and abs(width - 480) <= H3_SHORT_EDGE_TOLERANCE_PX:
        low, high = H3_PORTRAIT_RATIO_RANGE
        return low <= height / width <= high
    return False


def h3_delivered_above_episode(width: int, height: int, resolution: str | None,
                               aspect: str | None = None) -> str | None:
    """"768p" when a 480p episode's clip came back as the provider's larger native 768p raster, else None.

    Fleet device ...0334 E03 (2026-11-14): 31 units requested at 480p (episode lock, manifest and every
    transaction say 480p) were all delivered 768x1344.  The technical check failed every one of them on
    resolution (and the 4 s units on the H3 duration overrun, which is only accepted for a native raster);
    post-generation QA has no acceptance-order route, so the only way forward was 31 paid redos of clips
    that are not defective.  A delivery ABOVE the episode's resolution is a native H3 clip: the final cut is
    rescaled to the delivery raster either way.  The other direction stays a failure (a 768p episode never
    takes a 480p clip)."""
    if resolution == "480p" and h3_native_raster(width, height, "768p", aspect):
        return "768p"
    return None


def episode_h3_resolution(episode: str) -> str | None:
    """The episode's fixed H3 resolution (nalu_video_model); None for SD2 or when it cannot be resolved
    (the lock/selection gates own that failure -- QA then accepts either H3 raster as before)."""
    try:
        import nalu_video_model as _vm
        if _vm.episode_video_model(episode) != _vm.H3:
            return None
        return _vm.episode_video_resolution(episode)
    except Exception:  # noqa: BLE001 - measuring never depends on the selection being healthy
        return None


def episode_frame_aspect(episode: str) -> str | None:
    """"16:9" for a landscape episode (nalu_video_model, fixed per series); None for portrait or when it cannot be
    resolved (portrait checks, exactly as before 2026-12-02)."""
    try:
        import nalu_video_model as _vm
        aspect = _vm.episode_aspect_ratio(episode)
    except Exception:  # noqa: BLE001 - measuring never depends on the selection being healthy
        return None
    return aspect if aspect == "16:9" else None
AV_SYNC_TOLERANCE_SECONDS = 0.25
#: bounded per-unit parallelism for the FREE measurers (ffmpeg/ffprobe subprocesses, the
#: faster-whisper gate subprocess, the contact sheet).  Every unit's work is independent and
#: writes only under its own <postgen_dir>/<unit_id>/; results are collected and written in
#: the original (sorted) unit order so the JSON output is byte-for-byte the sequential one.
DEFAULT_UNIT_WORKERS = 4


def unit_workers(default: int = DEFAULT_UNIT_WORKERS) -> int:
    """NALU_QA_WORKERS=1 restores strictly sequential execution."""
    try:
        return max(1, int(os.environ.get("NALU_QA_WORKERS") or default))
    except ValueError:
        return default


def parallel_map(fn: Callable[[str], Any], keys: Iterable[str],
                 workers: int | None = None) -> dict[str, Any]:
    """fn(key) for every key on a bounded thread pool; results keyed so the caller emits
    them in its own order.  An exception in any unit propagates exactly as it would have
    sequentially (the run fails)."""
    keys = list(keys)
    workers = unit_workers() if workers is None else workers
    if workers <= 1 or len(keys) <= 1:
        return {key: fn(key) for key in keys}
    with ThreadPoolExecutor(max_workers=min(workers, len(keys))) as pool:
        futures = {key: pool.submit(fn, key) for key in keys}
        return {key: future.result() for key, future in futures.items()}


def _run(argv: list[Any], *, timeout: int = 1800) -> subprocess.CompletedProcess:
    env = dict(os.environ)
    env.pop("GIGGLE_API_KEY", None)
    env["PYTHONPATH"] = os.pathsep.join([str(ENGINE), str(ENGINE / "tools")])
    return subprocess.run([str(item) for item in argv], cwd=str(ENGINE), env=env,
                          capture_output=True, text=True, timeout=timeout)


# --------------------------------------------------------------------------- #
# deterministic technical measurement
# --------------------------------------------------------------------------- #
_PROBE_CACHE: dict[tuple[str, int, int], dict[str, Any]] = {}
_PROBE_LOCK = threading.Lock()


def ffprobe(media: Path) -> dict[str, Any]:
    """ffprobe streams+format; a successful probe is cached per (path, mtime, size) for the
    life of the process (technical_checks and contact_sheet both probe the same file)."""
    try:
        stat = media.stat()
        key: tuple[str, int, int] | None = (str(media), stat.st_mtime_ns, stat.st_size)
    except OSError:
        key = None
    if key is not None:
        with _PROBE_LOCK:
            cached = _PROBE_CACHE.get(key)
        if cached is not None:
            return copy.deepcopy(cached)
    completed = _run([require_ffprobe(), "-v", "error", "-print_format", "json",
                      "-show_format", "-show_streams", str(media)], timeout=300)
    if completed.returncode != 0:
        return {"ok": False, "error": (completed.stderr or "")[-1500:]}
    try:
        result = {"ok": True, **json.loads(completed.stdout)}
    except json.JSONDecodeError as exc:
        return {"ok": False, "error": f"ffprobe_json_unreadable:{exc}"}
    if key is not None:
        with _PROBE_LOCK:
            _PROBE_CACHE[key] = copy.deepcopy(result)
    return result


def _fraction(value: str | None) -> float | None:
    if not value or "/" not in str(value):
        try:
            return float(value)  # type: ignore[arg-type]
        except (TypeError, ValueError):
            return None
    num, _, den = str(value).partition("/")
    try:
        den_f = float(den)
        return float(num) / den_f if den_f else None
    except ValueError:
        return None


# seq=7 condition 3 (Roger 2026-09-13, E02+): a no-dialogue static hold longer than 2.0 s is a
# REJECT, not the D-18 advisory.  E01 keeps D-18 (delivered under the old rules).
PACING_POLICY_DEFAULT = {"static_hold_seconds_max": 2.0, "static_hold_motion_max": 1.5, "static_hold_reject": True,
                         "authority": "SUPERVISOR_ORDERS seq=7 PACING_E02_PLUS"}
PACING_POLICY_BY_EPISODE = {"E01": {"static_hold_seconds_max": 4.0, "static_hold_motion_max": 1.5,
                                    "static_hold_reject": False, "authority": "D-18 advisory (E01 as delivered)"}}


#: A customer's script sets its own silent beats (ROAN order 《Everyday finds》 E01, device 0430, 2026-12-16: "she
#: touches the old scratch" is 5 s of a locked camera): the hold is reported, the clip is not a reject.  A frozen picture
#: still fails.
PACING_POLICY_SCRIPT_GIVEN = {"static_hold_seconds_max": 4.0, "static_hold_motion_max": 1.5, "static_hold_reject": False,
                              "authority": "customer script sets the beats; D-18 advisory"}


def _script_given() -> bool:
    try:
        import adaptation_planner as _ap  # noqa: PLC0415
        runtime = os.environ.get("NALU_RUNTIME_ROOT")
        return bool(runtime) and _ap.fidelity_mode(runtime) == _ap.SCRIPT_FAITHFUL
    except Exception:  # noqa: BLE001 - unknown: the series rule
        return False


def pacing_policy(episode: str) -> dict[str, Any]:
    if _script_given():
        return dict(PACING_POLICY_SCRIPT_GIVEN)
    if _policy_profile.is_current():
        return dict(PACING_POLICY_DEFAULT)
    return dict(PACING_POLICY_BY_EPISODE.get(episode) or PACING_POLICY_DEFAULT)


def technical_checks(unit_id: str, media: Path, planned_duration: float | None,
                     out_dir: Path, designed_shot_count: int = 1,
                     pacing: dict[str, Any] | None = None,
                     asr_segments: list[dict[str, Any]] | None = None,
                     h3_resolution: str | None = None, aspect: str | None = None) -> dict[str, Any]:
    """The 12 allowed technical checks, each from a real measurement.

    aspect — "16:9" for a landscape episode (delivery 1280x720, H3 1344x768); None / "9:16" = portrait.

    asr_segments — the unit's measured speech segments (dialogue_check runs FIRST in measure()
    and hands them over, nalu D-28); static_hold_stats then knows which holds carry dialogue
    instead of treating every unit as silent (has_speech was always False before)."""
    checks: dict[str, dict[str, Any]] = {}
    supporting: dict[str, Any] = {}

    def record(name: str, status: str, **detail: Any) -> None:
        checks[name] = {"check": name, "status": status, **detail}

    if not media.is_file():
        for name in ALLOWED_TECHNICAL:
            record(name, "FAIL", reason=f"MEDIA_MISSING:{media}")
        return {"checks": checks, "supporting": supporting,
                "status": "FAIL", "failures": [f"MEDIA_MISSING:{media}"]}

    probe = ffprobe(media)
    if not probe.get("ok"):
        for name in ALLOWED_TECHNICAL:
            record(name, "FAIL", reason="DECODE_FAILED")
        record("decode", "FAIL", reason=probe.get("error"))
        return {"checks": checks, "supporting": {"ffprobe": probe},
                "status": "FAIL", "failures": ["DECODE_FAILED"]}

    streams = probe.get("streams") or []
    video = next((row for row in streams if row.get("codec_type") == "video"), None)
    audio = next((row for row in streams if row.get("codec_type") == "audio"), None)
    fmt = probe.get("format") or {}
    duration = float(fmt.get("duration") or 0.0)

    record("decode", "PASS", ffprobe_exit=0, stream_count=len(streams))
    record("corruption", "PASS" if video and duration > 0 else "FAIL",
           reason=None if video and duration > 0 else "NO_DECODABLE_VIDEO_STREAM",
           format_name=fmt.get("format_name"), size_bytes=fmt.get("size"))

    if planned_duration is None:
        record("duration", "PASS", measured_seconds=round(duration, 3),
               planned_seconds=None, note="no planned duration declared for this unit")
    else:
        delta = abs(duration - float(planned_duration))
        _w, _h = (int(video.get("width") or 0), int(video.get("height") or 0)) if video else (0, 0)
        h3_raster = bool(video) and (h3_native_raster(_w, _h, h3_resolution, aspect)
                                     or h3_delivered_above_episode(_w, _h, h3_resolution, aspect) is not None)
        over = duration - float(planned_duration)
        ok = delta <= DURATION_TOLERANCE_SECONDS or (h3_raster and 0 < over <= H3_DURATION_OVERRUN_SECONDS)
        record("duration", "PASS" if ok else "FAIL",
               measured_seconds=round(duration, 3),
               planned_seconds=float(planned_duration),
               delta_seconds=round(delta, 3), tolerance_seconds=DURATION_TOLERANCE_SECONDS,
               **({"h3_overrun_accepted_seconds": round(over, 3)} if ok and delta > DURATION_TOLERANCE_SECONDS else {}))

    width = int(video.get("width") or 0) if video else 0
    height = int(video.get("height") or 0) if video else 0
    # native unit rasters: seedance-2.0-pro 720p = 720x1280; MiniMax-H3 768p was delivered as 768x1344 on
    # the first H3 episode (E02, 2026-10-14) — the engine's earlier H3 builders assumed 768x1366, so any
    # 768-wide portrait frame between the two is accepted; MiniMax-H3 480p (owner 2026-11-12, new episodes)
    # is a 9:16 portrait with a 480 short edge (h3_native_raster).  Only the episode's own H3 resolution is
    # accepted when it is known.  The final cut is rescaled to TARGET either way.
    delivered_above = h3_delivered_above_episode(width, height, h3_resolution, aspect)
    h3_native = h3_native_raster(width, height, h3_resolution, aspect) or delivered_above is not None
    target = target_for(aspect)
    native_ok = (width, height) == (target["width"], target["height"]) or h3_native
    if aspect == "16:9":
        h3_expected = {"768p": "1344..1366x768", "480p": "(1.70..1.80 x height)x480(+-16) or 1344x768"}
        h3_any = "1344..1366x768 / 480p 16:9 (MiniMax-H3)"
    else:
        h3_expected = {"768p": "768x1344..1366", "480p": "480(+-16)x(1.70..1.80 x width)"}
        h3_any = "768x1344..1366 / 480p 9:16 (MiniMax-H3)"
    record("resolution", "PASS" if native_ok else "FAIL", measured=f"{width}x{height}",
           expected=(f"{target['width']}x{target['height']} (SD2) or "
                     + (f"{h3_expected[h3_resolution]} (MiniMax-H3 {h3_resolution})" if h3_resolution in h3_expected
                        else h3_any)),
           **({"h3_resolution": h3_resolution} if h3_resolution else {}),
           **({"observed_native_raster": f"{width}x{height}"} if h3_native else {}),
           **({"delivered_above_episode_resolution": delivered_above,
               "note": "provider delivered its larger native raster for a 480p request; accepted, "
                       "the final cut is rescaled"} if delivered_above else {}))
    ratio = (width / height) if height else 0.0
    expected_ratio = target["width"] / target["height"]
    record("aspect_ratio", "PASS" if abs(ratio - expected_ratio) < 0.01 or h3_native else "FAIL",
           measured=round(ratio, 5), expected=target["aspect_ratio"],
           expected_ratio=round(expected_ratio, 5))
    v_codec = str((video or {}).get("codec_name") or "")
    record("codec", "PASS" if v_codec in TARGET["video_codec"] else "FAIL",
           video_codec=v_codec, audio_codec=(audio or {}).get("codec_name"),
           accepted=sorted(TARGET["video_codec"]))
    record("audio_stream", "PASS" if audio else "FAIL",
           channels=(audio or {}).get("channels"),
           codec=(audio or {}).get("codec_name"),
           reason=None if audio else "AUDIO_STREAM_MISSING")
    sample_rate = int((audio or {}).get("sample_rate") or 0)
    # nalu D-18 (2026-09-13): Giggle SD2 delivers 44.1 kHz AAC on every unit (27/27 measured);
    # the 48 kHz target is the ASSEMBLY deliverable and S7 resamples.  Accepting the
    # provider-native rate here is a policy decision, the measurement stays verbatim.
    record("sample_rate", sample_rate_verdict(sample_rate),
           measured_hz=sample_rate, expected_hz=TARGET["audio_sample_rate"],
           unit_input_hz=sample_rate, delivery_output_hz=TARGET["audio_sample_rate"],
           accepted_unit_hz=sorted(ACCEPTED_UNIT_SAMPLE_RATES),
           assembly_resample_target_hz=TARGET["audio_sample_rate"])
    fps = _fraction((video or {}).get("avg_frame_rate")) or 0.0
    record("frame_rate", "PASS" if fps > 0 else "FAIL", measured_fps=round(fps, 4),
           r_frame_rate=(video or {}).get("r_frame_rate"))
    a_duration = float((audio or {}).get("duration") or 0.0) if audio else 0.0
    v_duration = float((video or {}).get("duration") or duration) if video else 0.0
    drift = abs(a_duration - v_duration) if (a_duration and v_duration) else 0.0
    record("av_sync", "PASS" if audio and drift <= AV_SYNC_TOLERANCE_SECONDS else "FAIL",
           audio_seconds=round(a_duration, 3), video_seconds=round(v_duration, 3),
           drift_seconds=round(drift, 3), tolerance_seconds=AV_SYNC_TOLERANCE_SECONDS,
           reason=None if audio else "AUDIO_STREAM_MISSING")

    # black_frame + freeze — the engine's own library functions
    try:
        ci = engine_module("run_regression_ci")
        black = ci.pure_black_frame_stats(require_ffmpeg(), media)
        record("black_frame", black.get("status", "FAIL"),
               frames=black.get("frames"), policy=black.get("policy"),
               failures=black.get("failures"))
        metadata = out_dir / f"{unit_id}_motion.txt"
        metadata.parent.mkdir(parents=True, exist_ok=True)
        motion = ci.adjacent_motion_values(require_ffmpeg(), media, metadata)
        thresholds = getattr(ci, "FROZEN_THRESHOLDS", {})
        freeze = ci.freeze_stats(motion, fps or 24.0,
                                float(thresholds.get("freeze_motion", 0.15)),
                                float(thresholds.get("min_freeze_seconds", 1.5)),
                                duration)
        cuts = ci.scene_cut_times(require_ffmpeg(), media)
        pacing = dict(pacing or PACING_POLICY_DEFAULT)
        asr_payload = {"segments": [seg for seg in (asr_segments or []) if isinstance(seg, dict)]} \
            if asr_segments else None
        static = ci.static_hold_stats(motion, fps or 24.0, cuts, duration, asr_payload,
                                      float(pacing.get("static_hold_motion_max", thresholds.get("static_hold_motion_max", 1.5))),
                                      float(pacing.get("static_hold_seconds_max", thresholds.get("static_hold_seconds_max", 4.0))))
        frozen_runs = freeze.get("frozen_runs") or []
        # nalu D-18: static_hold_stats (run_regression_ci) rates every cut-segment of an
        # ASSEMBLED episode; a single continuous 4-10 s provider unit is one segment and a calm
        # night shot (mean adjacent-frame motion 0.4-1.5) trips "unmotivated_static_hold"
        # although nothing is frozen (frozen_runs empty).  True freezes still FAIL; a
        # static-hold-only finding is an advisory that the basic-plot review must confirm the
        # beat actually happens (major_event_presence).
        # a provider unit's internal cuts are its own designed editorial shots (each a
        # continuous take); the assembled-episode static-hold rule is advisory for them too
        static_only = (not frozen_runs and static.get("status") != "PASS"
                       and len(cuts) + 1 <= max(int(designed_shot_count or 1), 1)
                       and not bool(pacing.get("static_hold_reject")))
        record("freeze", "PASS" if not frozen_runs and (static.get("status") == "PASS" or static_only)
               else "FAIL",
               static_hold_advisory=("SINGLE_SHOT_STATIC_HOLD_ADVISORY_CONFIRM_BEAT_IN_PLOT_REVIEW"
                                     if static_only else None),
               frozen_runs=frozen_runs,
               frozen_total_seconds=freeze.get("frozen_total_seconds"),
               freeze_motion_threshold=freeze.get("freeze_motion_threshold"),
               min_freeze_seconds=freeze.get("min_freeze_seconds"),
               static_hold_status=static.get("status"),
               static_hold_failures=static.get("failures"),
               pacing_policy=pacing)
        supporting["freeze_stats"] = freeze
        supporting["static_hold_stats"] = static
        supporting["static_hold_speech_segments"] = len((asr_payload or {}).get("segments") or [])
        supporting["scene_cut_count"] = len(cuts)
    except Exception as exc:  # noqa: BLE001 — an unmeasurable check is a FAIL
        record("black_frame", "FAIL", reason=f"MEASURER_ERROR:{type(exc).__name__}:{exc}")
        record("freeze", "FAIL", reason=f"MEASURER_ERROR:{type(exc).__name__}:{exc}")

    # supporting-only measurers (never surfaced as a check name)
    cadence_out = out_dir / f"{unit_id}_frame_cadence_audit.json"
    cadence = _run([VENV, ENGINE / "tools/frame_cadence_audit.py", "--video", media,
                    "--out", cadence_out, "--ffmpeg", require_ffmpeg(),
                    "--audit-scope", "VIDEO_ONLY_DIAGNOSTIC"])
    cadence_report = read_json(cadence_out, {}) or {}
    supporting["frame_cadence_audit"] = {
        "exit_code": cadence.returncode, "report": str(cadence_out),
        "status": cadence_report.get("status"),
        "failures": cadence_report.get("failures"),
    }
    brightness_out = out_dir / f"{unit_id}_source_brightness_jump_audit.json"
    brightness = _run([VENV, ENGINE / "tools/source_brightness_jump_audit.py",
                       "--video", media, "--ffmpeg", require_ffmpeg(), "--out", brightness_out])
    brightness_report = read_json(brightness_out, {}) or {}
    supporting["source_brightness_jump_audit"] = {
        "exit_code": brightness.returncode, "report": str(brightness_out),
        "status": brightness_report.get("status"),
        "max_adjacent_jump": brightness_report.get("max_adjacent_jump"),
    }
    if supporting["frame_cadence_audit"]["status"] == "FAIL":
        # nalu D-18: the engine runs this audit as VIDEO_ONLY_DIAGNOSTIC; a periodic duplicate
        # cadence in a provider clip is recorded as an advisory (P2, judder) on the frame_rate
        # check, not promoted to a technical FAIL.
        checks["frame_rate"]["cadence_advisory"] = supporting["frame_cadence_audit"]["failures"]
        checks["frame_rate"]["cadence_severity"] = "P2_ADVISORY"
    if supporting["source_brightness_jump_audit"]["status"] not in (None, "PASS"):
        checks["black_frame"].setdefault("supporting_failures", []).append(
            f"SOURCE_BRIGHTNESS_JUMP:{supporting['source_brightness_jump_audit']['status']}")

    failures = [f"{name}:{row.get('reason') or row['status']}"
                for name, row in checks.items() if row["status"] != "PASS"]
    return {"checks": checks, "supporting": supporting,
            "status": "PASS" if not failures else "FAIL", "failures": failures,
            "ffprobe": {"format": fmt, "video": video, "audio": audio}}


# --------------------------------------------------------------------------- #
# ASR dialogue presence, with homophones recorded and never rejected
# --------------------------------------------------------------------------- #
def _pinyin(text: str) -> list[str]:
    from pypinyin import Style, lazy_pinyin
    return lazy_pinyin(text, style=Style.NORMAL, errors="ignore")


def adjudicate_homophones(expected: str, transcript: str,
                          variants: dict[str, str]) -> dict[str, Any]:
    """Decide whether a divergence is only a homophone / orthographic variant.

    Recorded, never rejected — the policy's central rule.
    """
    def normalise(text: str) -> str:
        for source, target in (variants or {}).items():
            text = text.replace(source, target)
        return "".join(ch for ch in text if "一" <= ch <= "鿿")

    exp_n, got_n = normalise(expected), normalise(transcript)
    if not exp_n:
        return {"applicable": False}
    if exp_n in got_n:
        return {"applicable": True, "type": "EXACT_AFTER_ORTHOGRAPHIC_NORMALISATION",
                "homophone_only": True, "confidence": 1.0}
    exp_p, got_p = _pinyin(exp_n), _pinyin(got_n)
    if not exp_p:
        return {"applicable": False}
    joined = "".join(got_p)
    homophone_only = "".join(exp_p) in joined
    matched = sum(1 for syllable in exp_p if syllable in got_p)
    return {
        "applicable": True,
        "type": "HOMOPHONE_OR_SCRIPT_VARIANT",
        "homophone_only": homophone_only,
        "pinyin_recall": round(matched / len(exp_p), 4),
        "expected_pinyin": exp_p,
        "observed_pinyin_contains_expected": homophone_only,
        "confidence": 1.0 if homophone_only else round(matched / len(exp_p), 4),
        "rule": "recorded, never a rejection cause "
                "(BASIC_DIALOGUE_QA_POLICY.homophone_handling)",
    }



_OPENCC = None
_OPENCC_LOCK = threading.Lock()


def _t2s(text: str) -> str:
    global _OPENCC
    try:
        with _OPENCC_LOCK:
            if _OPENCC is None:
                import opencc  # type: ignore
                _OPENCC = opencc.OpenCC("t2s")
            return _OPENCC.convert(text)
    except Exception:  # noqa: BLE001
        # no opencc on the device: the vendored character table (0899 E20 2026-11-30)
        return _lang.t2s(text)


#: ASR is strictly serialised: one faster-whisper process/model at a time.  Measured with
#: four concurrent whisper subprocesses on the 8-core box: the summed ASR time rose from
#: 88 s to 200 s (no gain, ctranslate2 already uses every core) and one subprocess hit the
#: known ctranslate2/libomp exit-time abort (recursive_mutex lock failed, exit -6, report
#: already written) — a recorded gate_exit_code that must not vary run to run.
_ASR_LOCK = threading.RLock()
_WHISPER = None
#: ja / ko models (ja prefers a locally installed "medium", owner 2026-11-18), keyed by model reference;
#: zh / en keep the single historical "small" instance above
_WHISPER_BY_MODEL: dict[str, Any] = {}


def _whisper_model_name(language: str = "zh") -> str:
    if language not in ("ja", "ko"):
        return "small"
    try:
        from portable_runtime import language_whisper_model_name  # engine tools/ on sys.path
    except ImportError:  # pragma: no cover
        try:
            sys.path.insert(0, str(ENGINE / "tools"))
            from portable_runtime import language_whisper_model_name
        except ImportError:
            return "small"
    return language_whisper_model_name(language)


def _whisper_model_locked(language: str = "zh"):
    """The in-process faster-whisper model, loaded once.  Call with _ASR_LOCK held; the
    model is used from that lock only (the transcribe generator does its work on iteration)."""
    global _WHISPER
    if language in ("ja", "ko"):
        name = _whisper_model_name(language)
        if name == "small" and _WHISPER is not None:
            return _WHISPER
        if name not in _WHISPER_BY_MODEL:
            from faster_whisper import WhisperModel  # type: ignore
            _WHISPER_BY_MODEL[name] = WhisperModel(name, device="cpu", compute_type="int8")
        return _WHISPER_BY_MODEL[name]
    if _WHISPER is None:
        from faster_whisper import WhisperModel  # type: ignore
        _WHISPER = WhisperModel("small", device="cpu", compute_type="int8")
    return _WHISPER


def _has_chinese(value: str) -> bool:
    return any("\u4e00" <= ch <= "\u9fff" for ch in value)


def _has_speech_text(value: str, language: str = "zh") -> bool:
    """zh: any CJK ideograph; en: any Latin letter; ja: kana or kanji; ko: Hangul; es: any Latin word."""
    if language == "en":
        return any(("a" <= ch <= "z") or ("A" <= ch <= "Z") for ch in value)
    if language in ("ja", "ko", "es"):
        return bool(_lang.normalise(value, language))
    return _has_chinese(value)


def _script_normalise(text: str, language: str = "zh") -> str:
    """Traditional -> simplified only for Chinese; English text is returned unchanged."""
    return _t2s(text) if language == "zh" else text


def _speech_codes(language: str = "zh") -> dict[str, str]:
    """The source_video_dialogue_gate failure codes for this language."""
    if language in ("en", "ja", "ko", "es"):  # source_video_dialogue_gate reports the language-neutral codes
        return {"missing": "native_speech_missing",
                "unexpected": "unexpected_native_speech_present"}
    return {"missing": "native_mandarin_speech_missing",
            "unexpected": "unexpected_native_mandarin_speech_present"}


LOW_CONFIDENCE_NO_SPEECH_MAX = 0.8
LOW_CONFIDENCE_LOGPROB_MIN = -1.5


def _vad_speech_in_silent_unit(media: Path) -> dict[str, Any]:
    """VAD over the whole clip of a unit with no scripted line (tools/silent_unit_stray_speech.measure_placed): any
    speech run >= FLAG_SPEECH_SECONDS (0.3 s) is a flagged stray voice.  Recorded for S7 (which mutes it on the clip
    it places), never a reject; an unmeasurable clip records the error."""
    try:
        stray = engine_module("silent_unit_stray_speech")
        probe = subprocess.run([require_ffprobe(), "-v", "error", "-show_entries", "format=duration", "-of",
                                "csv=p=0", str(media)], capture_output=True, text=True, check=False)
        duration = float(probe.stdout.strip() or 0.0)
        measured = stray.measure_placed(media, 0.0, duration, ffmpeg=require_ffmpeg())
        windows = measured["windows"]
        flagged = [w for w in windows if w[1] - w[0] >= stray.FLAG_SPEECH_SECONDS - 1e-9]
        return {"type": "VAD_SPEECH_IN_SILENT_UNIT", "method": measured["method"], "windows": windows,
                "flagged_windows": flagged, "speech_seconds": round(sum(b - a for a, b in windows), 3),
                "flag_speech_seconds": stray.FLAG_SPEECH_SECONDS, "flagged": bool(flagged),
                "rule": "a VAD speech run >= flag_speech_seconds in a unit with no scripted line is a stray voice; "
                        "recorded, muted at S7 on the placed clip, never a reject"}
    except Exception as exc:  # noqa: BLE001 -- a measurement, never a blocker
        return {"type": "VAD_SPEECH_IN_SILENT_UNIT", "error": f"{type(exc).__name__}: {exc}", "flagged": False}


def _verify_no_speech(media: Path, language: str = "zh") -> dict[str, Any]:
    """Second faster-whisper pass exposing per-segment no_speech_prob / avg_logprob."""
    try:
        rows = []
        with _ASR_LOCK:
            model = _whisper_model_locked(language)
            segments, _info = model.transcribe(str(media), language=language, beam_size=5, vad_filter=True,
                                               word_timestamps=True)
            for seg in segments:
                text = seg.text.strip()
                hallucination = any(pat.lower() in text.lower() for pat in ASR_HALLUCINATION_PATTERNS)
                rows.append({"start": round(seg.start, 2), "end": round(seg.end, 2), "text": text,
                             "words": [{"start": round(float(w.start), 3), "end": round(float(w.end), 3), "word": str(w.word)}
                                       for w in (seg.words or [])],
                             "no_speech_prob": round(float(seg.no_speech_prob), 3),
                             "avg_logprob": round(float(seg.avg_logprob), 3),
                             "known_hallucination_pattern": hallucination})
        real = [r for r in rows if not r["known_hallucination_pattern"]
                and r["no_speech_prob"] < 0.5 and r["avg_logprob"] > -1.0
                and (any("一" <= ch <= "鿿" for ch in r["text"]) if language == "zh"
                     else _has_speech_text(r["text"], language))]
        # device 1101 E24 (2026-11-23): murmured names in silent shots decoded at low confidence and were dropped as
        # "not dialogue".  The lowered bar only RECORDS them (S7 mutes them, free); it never adds a reject.
        low = [r for r in rows if r not in real and not r["known_hallucination_pattern"]
               and r["no_speech_prob"] < LOW_CONFIDENCE_NO_SPEECH_MAX and r["avg_logprob"] > LOW_CONFIDENCE_LOGPROB_MIN
               and _has_speech_text(r["text"], language)]
        return {"type": "ASR_NO_SPEECH_VERIFICATION", "segments": rows, "real_speech_segments": real,
                "low_confidence_speech_segments": low,
                "rule": "known whisper boilerplate on non-speech audio, or no_speech_prob>=0.5, or "
                        "avg_logprob<=-1.0 is not Mandarin dialogue; no_speech_prob<0.8 and avg_logprob>-1.5 is "
                        "recorded as low-confidence speech (muted at S7, never a reject)"}
    except Exception as exc:  # noqa: BLE001
        return {"type": "ASR_NO_SPEECH_VERIFICATION", "error": f"{type(exc).__name__}: {exc}",
                "real_speech_segments": None}


def _measure_tail(media: Path, segments: list[dict[str, Any]]) -> dict[str, Any]:
    """RMS of the final 120 ms versus the last speech segment's RMS (ffmpeg astats)."""
    import re as _re
    def rms(start: float, dur: float) -> float | None:
        proc = subprocess.run([require_ffmpeg(), "-hide_banner", "-nostats", "-ss", f"{max(start, 0):.3f}", "-t", f"{dur:.3f}",
                               "-i", str(media), "-vn", "-af", "astats=measure_overall=RMS_level:measure_perchannel=none",
                               "-f", "null", "-"], capture_output=True, text=True, check=False)
        m = _re.findall(r"RMS level dB:\s*(-?[0-9.]+|-inf)", proc.stderr)
        if not m:
            return None
        value = m[-1]
        return -120.0 if value == "-inf" else float(value)
    try:
        probe = subprocess.run([require_ffprobe(), "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", str(media)],
                               capture_output=True, text=True, check=False)
        duration = float(probe.stdout.strip() or 0)
    except Exception:  # noqa: BLE001
        duration = 0.0
    last = segments[-1] if segments else {}
    seg_start = float(last.get("start") or 0.0)
    seg_end = min(float(last.get("end") or duration), duration)
    speech_db = rms(seg_start, max(seg_end - seg_start - 0.12, 0.2))
    tail_db = rms(max(duration - 0.12, 0.0), 0.12)
    if speech_db is None or tail_db is None:
        return {"type": "DIALOGUE_TAIL_MEASUREMENT", "status": "UNMEASURABLE"}
    drop = speech_db - tail_db
    status = "TAIL_DECAYED_NOT_CLIPPED" if drop >= 6.0 else "TAIL_STILL_AT_SPEECH_LEVEL_POSSIBLY_CLIPPED"
    result = {"type": "DIALOGUE_TAIL_MEASUREMENT", "status": status, "duration_seconds": round(duration, 3),
              "last_segment": last, "speech_rms_db": speech_db, "final_120ms_rms_db": tail_db,
              "drop_db": round(drop, 2), "rule": "final 120 ms at least 6 dB below the last speech segment = decayed"}
    if status == "TAIL_STILL_AT_SPEECH_LEVEL_POSSIBLY_CLIPPED":
        # nalu D-72 (E07 VU-018): a loud final 120 ms is not always the line running into the cut — an
        # action unit often ends on a foley transient (a grabbed antler, a footfall).  Measure the 330 ms
        # immediately BEFORE that window: speech cannot resume after a third of a second of silence, so a
        # gap at least 6 dB under the speech level proves the line ended and the last burst is another
        # sound.  Only this measured gap clears the failure; a tail loud throughout stays FAIL.
        gap_db = rms(max(duration - 0.45, 0.0), 0.33)
        result["pre_tail_330ms_rms_db"] = gap_db
        if gap_db is not None:
            result["pre_tail_drop_db"] = round(speech_db - gap_db, 2)
            if speech_db - gap_db >= 6.0:
                result["status"] = "TAIL_DECAYED_THEN_LATE_NON_SPEECH_TRANSIENT"
                result["rule_secondary"] = ("the 330 ms before the final 120 ms is at least 6 dB under the "
                                            "speech level = the line ended before the cut; the final burst "
                                            "is a non-speech transient")
    return result

def _rate_segments(media: Path, segments: list[dict[str, Any]],
                   language: str = "zh") -> list[dict[str, Any]]:
    """Segments for the seq=29 rule-6 speech-rate measurement.  The engine dialogue gate's rows carry
    padded VAD-chunk bounds (a 4-character line spanning a 7.6 s wind chunk), which under-measures cps;
    when they carry no per-word timing, take one word-timestamp pass (same model, beam 1) so the
    realised speech time is the sum of word spans.  Falls back to the given rows on any failure."""
    rows = [r for r in (segments or []) if isinstance(r, dict)]
    if not rows or any(r.get("words") for r in rows):
        return rows
    try:
        with _ASR_LOCK:
            model = _whisper_model_locked(language)
            segs, _info = model.transcribe(str(media), language=language, beam_size=1, vad_filter=True,
                                           word_timestamps=True)
            timed = [{"start": round(float(seg.start), 2), "end": round(float(seg.end), 2),
                      "text": _script_normalise(str(seg.text).strip(), language),
                      "words": [{"start": round(float(w.start), 3), "end": round(float(w.end), 3), "word": str(w.word)}
                                for w in (seg.words or [])],
                      "timing_pass": "WORD_TIMESTAMPS_BEAM1"} for seg in segs]
        return timed if any(t["words"] for t in timed) else rows
    except Exception:  # noqa: BLE001
        return rows


def _reverify_dialogue(media: Path, expected_texts: list[str], language: str = "zh") -> dict[str, Any]:
    """In-process faster-whisper (small, int8) with vad_filter + beam 1; character recall of the
    expected spoken text after t2s normalisation.  Never rejects on its own — only rescues a
    recall miss whose gate transcript was known hallucination boilerplate."""
    import re as _re
    try:
        with _ASR_LOCK:
            model = _whisper_model_locked(language)
            segments, _info = model.transcribe(str(media), language=language, beam_size=1, vad_filter=True,
                                               word_timestamps=True)
            rows = [{"start": round(float(seg.start), 2), "end": round(float(seg.end), 2),
                     "text": _script_normalise(str(seg.text).strip(), language),
                     "words": [{"start": round(float(w.start), 3), "end": round(float(w.end), 3), "word": str(w.word)}
                               for w in (seg.words or [])]}
                    for seg in segments]
    except Exception as exc:  # noqa: BLE001
        return {"status": "REVERIFY_FAILED", "error": f"{type(exc).__name__}: {exc}", "recall": None}
    transcript = (" " if language == "en" else _lang.profile(language).joiner).join(r["text"] for r in rows)
    if any(pat.lower() in transcript.lower() for pat in ASR_HALLUCINATION_PATTERNS):
        return {"status": "STILL_HALLUCINATION", "transcript": transcript, "segments": rows, "recall": 0.0}
    from collections import Counter
    if language in ("en", "es"):
        # en: contractions compare as their expansion; es: lower-case, accents folded, ¿ ¡ dropped
        words = lambda t: _lang.normalise(t, language).split()  # noqa: E731
        exp_w, got_w = words(" ".join(expected_texts)), words(transcript)
        if not exp_w:
            return {"status": "NO_EXPECTED_TEXT", "transcript": transcript, "segments": rows, "recall": None}
        ce, cg = Counter(exp_w), Counter(got_w)
        hit = sum(min(n, cg.get(w, 0)) for w, n in ce.items())
        return {"status": "REVERIFIED", "method": f"faster-whisper small int8, language={language}, beam_size=1, "
                                                  "vad_filter=True; lowercase word recall",
                "transcript": transcript, "segments": rows, "recall": round(hit / max(1, len(exp_w)), 3)}
    if language in ("ja", "ko"):
        # character recall on the lang_profile normalisation (ja: katakana -> hiragana, never t2s;
        # ko: Hangul syllables, word spaces dropped)
        exp = _lang.normalise("".join(expected_texts), language); got = _lang.normalise(transcript, language)
        if not exp:
            return {"status": "NO_EXPECTED_TEXT", "transcript": transcript, "segments": rows, "recall": None}
        ce, cg = Counter(exp), Counter(got)
        hit = sum(min(n, cg.get(ch, 0)) for ch, n in ce.items())
        return {"status": "REVERIFIED",
                "method": f"faster-whisper {_whisper_model_name(language)} int8, language={language}, beam_size=1, "
                          "vad_filter=True; character recall after lang_profile normalisation",
                "transcript": transcript, "segments": rows, "recall": round(hit / max(1, len(exp)), 3)}
    clean = lambda t: _re.sub(r"[^\u4e00-\u9fff0-9a-zA-Z]", "", _t2s(str(t)))
    exp = clean("".join(expected_texts)); got = clean(transcript)
    if not exp:
        return {"status": "NO_EXPECTED_TEXT", "transcript": transcript, "segments": rows, "recall": None}
    ce, cg = Counter(exp), Counter(got)
    hit = sum(min(n, cg.get(ch, 0)) for ch, n in ce.items())
    recall = round(hit / max(1, len(exp)), 3)
    return {"status": "REVERIFIED", "method": "faster-whisper small int8, language=zh, beam_size=1, vad_filter=True; character recall after t2s",
            "transcript": transcript, "segments": rows, "recall": recall}


def dialogue_check(unit_id: str, media: Path, expected_dialogue: list[dict[str, Any]],
                   out_dir: Path, language: str = "zh") -> dict[str, Any]:
    policy = read_json(DIALOGUE_QA_POLICY, {}) or {}
    rules = policy.get("rules") or {}
    asr = policy.get("asr") or {}
    minimum_recall = float(rules.get("minimum_recall", 0.55))
    variants = (policy.get("homophone_handling") or {}).get("orthographic_variants") or {}
    out_dir.mkdir(parents=True, exist_ok=True)
    dialogue_json = out_dir / f"{unit_id}_dialogue_contract.json"
    # the plot expectations carry "speaker：text"; only the spoken text is a recall target
    # (2026-09-13: "秦铭：陆哥。" vs transcript "陆哥" scored 0.5 and rejected E01-VU-011)
    def spoken_only(value: Any) -> str:
        text = str(value or "")
        if language in ("en", "ja", "ko", "es"):
            # English plots write "Name: line" (ASCII colon); names run longer than CJK names
            # (Japanese / Korean plots may use either colon).
            head = text[:32]
            for mark in ("：", ":"):
                if mark in head:
                    return text.split(mark, 1)[1].strip()
            return text
        return text.split("：", 1)[1] if "：" in text[:8] else text
    codes = _speech_codes(language)
    write_json(dialogue_json, {"dialogue": [
        {"dia_id": f"{row.get('shot_id')}-D-{index}", "spoken_text": spoken_only(row.get("spoken_text"))}
        for index, row in enumerate(expected_dialogue, 1)]})
    report = out_dir / f"{unit_id}_source_video_dialogue_gate.json"
    argv = [VENV, ENGINE / "tools/source_video_dialogue_gate.py",
            "--video", media, "--dialogue-json", dialogue_json, "--out", report,
            "--minimum-recall", minimum_recall, "--ffprobe", require_ffprobe(),
            "--language", language]
    if language in ("ja", "ko"):
        # the policy's "small" is the zh / en model; ja prefers a locally installed "medium" (owner 2026-11-18)
        argv += ["--model", _whisper_model_name(language)]
    elif asr.get("model"):
        argv += ["--model", asr["model"]]
    if not expected_dialogue:
        argv += ["--require-no-dialogue"]
    with _ASR_LOCK:
        completed = _run(argv, timeout=3600)
    payload = read_json(report, {}) or {}
    failures = list(payload.get("failures") or [])
    adjudications: list[dict[str, Any]] = []
    machine_adjudications: list[dict[str, Any]] = []
    advisories: list[str] = []
    # nalu D-18a: whisper emits traditional characters at times (陸哥 / 讓我看一看); an
    # orthographic variant is RECORDED, never rejected (policy) — normalise t2s first.
    t2s = _script_normalise(str(payload.get("transcript") or ""), language)
    if t2s != str(payload.get("transcript") or ""):
        payload["transcript_t2s"] = t2s
        machine_adjudications.append({"type": "ORTHOGRAPHIC_VARIANT_TRADITIONAL_TO_SIMPLIFIED",
                                      "original": payload.get("transcript"), "normalised": t2s})
        payload["transcript"] = t2s
    # nalu D-18b: a "no dialogue" unit whose only transcript is a known whisper hallucination
    # on non-speech audio is re-verified with a second faster-whisper pass that exposes
    # no_speech_prob / avg_logprob per segment; only real speech keeps the failure.
    if not expected_dialogue and codes["unexpected"] in failures:
        verify = _verify_no_speech(media, language)
        machine_adjudications.append(verify)
        if verify.get("real_speech_segments") == []:
            failures = [v for v in failures if v != codes["unexpected"]]
        elif verify.get("real_speech_segments"):
            # H3 murmurs in some silent units although the prompt says nobody speaks (fleet 2026-11-13, 10
            # devices).  A reroll repeats the same prompt; the murmur is muted on the native cut at S7 instead
            # (tools/silent_unit_stray_speech.py, free).  Recorded, not rejected, while it is a minority of the clip.
            stray = engine_module("silent_unit_stray_speech").assess(
                verify["real_speech_segments"], payload.get("duration_seconds"))
            machine_adjudications.append(stray)
            if stray["mutable"]:
                failures = [v for v in failures if v != codes["unexpected"]]
                advisories.append(f"dialogue:{codes['unexpected']}:MUTED_AT_S7:{stray['speech_seconds']:g}s")
    # device 1101 E24 (2026-11-23): the gate's own whisper+VAD pass dropped murmured voices in silent shots; every
    # unit with no scripted line gets a VAD pass of its own -- any speech run >= 0.3 s is flagged (advisory; S7 mutes)
    if not expected_dialogue:
        vad = _vad_speech_in_silent_unit(media)
        machine_adjudications.append(vad)
        low = [r for row in machine_adjudications if row.get("type") == "ASR_NO_SPEECH_VERIFICATION"
               for r in row.get("low_confidence_speech_segments") or []]
        if vad.get("flagged") or low:
            seconds = vad.get("speech_seconds") or round(sum(float(r["end"]) - float(r["start"]) for r in low), 3)
            advisories.append(f"dialogue:vad_speech_in_silent_unit:MUTED_AT_S7:{float(seconds):g}s")
    # nalu D-18d (E04 VU-012): the engine gate primes whisper with initial_prompt=<expected text>;
    # on some clips that primed decode degenerates to a single replacement char ("\ufffd") and the
    # gate reports native_mandarin_speech_missing although the line is spoken.  Re-verify with an
    # UNPRIMED pass (same model, vad on); the failure is cleared only when the expected line is
    # actually recalled (>= minimum_recall) and every segment is real speech.
    if expected_dialogue and codes["missing"] in failures \
            and not _has_speech_text(str(payload.get("transcript") or ""), language):
        verify = _verify_no_speech(media, language)
        gate = engine_module("source_video_dialogue_gate")
        joiner = " " if language == "en" else _lang.profile(language).joiner
        expected_join = joiner.join(spoken_only(row.get("spoken_text")) for row in expected_dialogue)
        second = joiner.join(r["text"] for r in (verify.get("segments") or []))
        second_recall = gate.recall(expected_join, _script_normalise(second, language), language) if second else 0.0
        verify = dict(verify, type="ASR_DEGENERATE_PRIMED_DECODE_REVERIFIED",
                      primed_transcript=payload.get("transcript"), unprimed_transcript=second,
                      unprimed_recall=round(second_recall, 3), minimum_recall=minimum_recall,
                      rule="primed decode returned no Chinese; an unprimed pass that recalls the expected "
                           "line at >= minimum_recall with real-speech segments only proves the line is spoken")
        machine_adjudications.append(verify)
        if second and second_recall >= minimum_recall and verify.get("real_speech_segments") \
                and len(verify["real_speech_segments"]) == len(verify.get("segments") or []):
            failures = [v for v in failures if v != codes["missing"]]
            payload["transcript_unprimed"] = second
    # nalu D-18c: "tail clipped or unverified" is VERIFIED by measuring the audio envelope of
    # the last 120 ms against the last speech segment; a decayed tail is not clipped.
    if "dialogue_tail_clipped_or_unverified" in failures:
        tail = _measure_tail(media, payload.get("segments") or [])
        machine_adjudications.append(tail)
        if tail.get("status") in ("TAIL_DECAYED_NOT_CLIPPED", "TAIL_DECAYED_THEN_LATE_NON_SPEECH_TRANSIENT"):
            failures = [v for v in failures if v != "dialogue_tail_clipped_or_unverified"]
    # homophone / pinyin adjudication is a Chinese-only rescue; English recall misses stay failures
    if expected_dialogue and payload and language == "zh":
        transcript = str(payload.get("transcript") or "")
        for row in expected_dialogue:
            verdict = adjudicate_homophones(spoken_only(row.get("spoken_text")),
                                            transcript, variants)
            verdict["shot_id"] = row.get("shot_id")
            verdict["expected"] = row.get("spoken_text")
            adjudications.append(verdict)
        # a recall miss that is only a homophone/script variant is recorded, not rejected
        if all(row.get("homophone_only") for row in adjudications if row.get("applicable")) \
                and adjudications:
            failures = [value for value in failures
                        if not str(value).startswith("dialogue_recall_below_threshold")]
    # nalu D-28 (2026-09-14): the engine gate's whisper pass can emit a known boilerplate
    # hallucination ("优优独播剧场 / YoYo Television Series Exclusive") or a stray name on real
    # dialogue audio.  When recall failed AND the transcript is such boilerplate (or empty),
    # re-transcribe in-process with VAD + greedy decoding (the parameters that recovered the
    # lines by hand) and re-score character recall against the expected spoken text.
    recall_failed = any(str(v).startswith("dialogue_recall_below_threshold") for v in failures)
    transcript_now = str(payload.get("transcript") or "")
    boilerplate = (not transcript_now.strip()) or any(pat.lower() in transcript_now.lower() for pat in ASR_HALLUCINATION_PATTERNS)
    # (2026-09-14, E02-VU-024) a stray name ("陆泽") in place of a 4-character line is the same
    # decoding failure without the boilerplate signature — every recall miss gets the second
    # pass; both transcripts are recorded, and only a measured recall >= minimum rescues it.
    if expected_dialogue and recall_failed:
        payload["transcript_gate_pass"] = transcript_now
        payload["gate_transcript_was_hallucination_boilerplate"] = boilerplate
        rv = _reverify_dialogue(media, [spoken_only(r.get("spoken_text")) for r in expected_dialogue], language)
        machine_adjudications.append({"type": "ASR_HALLUCINATION_REVERIFIED_WITH_VAD", **rv})
        if rv.get("recall") is not None and rv["recall"] >= minimum_recall:
            failures = [v for v in failures if not str(v).startswith("dialogue_recall_below_threshold")]
            payload["transcript"] = rv["transcript"]
            payload["recall_score"] = rv["recall"]
            payload["segments"] = rv["segments"]
            # nalu D-28b (E04 VU-012): a hallucinating primed pass also invents segment TIMES
            # (26 s of segments on a 5 s clip), so the gate's "tail clipped" verdict was computed
            # on phantom timing (D-18c then reports UNMEASURABLE).  Re-measure the tail on the
            # reverified real-speech segments; only a measured decay clears the failure.
            if "dialogue_tail_clipped_or_unverified" in failures and rv.get("segments"):
                tail2 = _measure_tail(media, rv["segments"])
                tail2["type"] = "DIALOGUE_TAIL_REMEASURED_ON_REVERIFIED_SEGMENTS"
                machine_adjudications.append(tail2)
                if tail2.get("status") in ("TAIL_DECAYED_NOT_CLIPPED", "TAIL_DECAYED_THEN_LATE_NON_SPEECH_TRANSIENT"):
                    failures = [v for v in failures if v != "dialogue_tail_clipped_or_unverified"]
    status = "PASS" if completed.returncode == 0 or not failures else "FAIL"
    return {
        "check": "major_dialogue_presence_asr_support",
        "status": status,
        "language": language,
        "policy": str(DIALOGUE_QA_POLICY),
        "expected_line_count": len(expected_dialogue),
        "recall_score": payload.get("recall_score"),
        "minimum_recall": minimum_recall,
        "transcript": payload.get("transcript"),
        "segments": payload.get("segments"),
        "gate_exit_code": completed.returncode,
        "gate_report": str(report),
        "gate_status": payload.get("status"),
        "failures": failures,
        "advisories": advisories,
        "duration_seconds": payload.get("duration_seconds"),
        "machine_adjudications": machine_adjudications,
        "homophone_adjudications": adjudications,
        "homophone_rule": "RECORDED_NOT_REJECTED",
        "stderr_tail": (completed.stderr or "")[-800:],
    }


# --------------------------------------------------------------------------- #
# contact sheets for the basic-plot VLM review
# --------------------------------------------------------------------------- #
def contact_sheet(unit_id: str, media: Path, out_dir: Path,
                  fps: float = 2.0, columns: int = 6) -> dict[str, Any]:
    out_dir.mkdir(parents=True, exist_ok=True)
    sheet = out_dir / "contact_sheet_2fps.png"
    if not media.is_file():
        return {"status": "MEDIA_MISSING", "path": str(sheet), "media": str(media)}
    # ffmpeg's tile filter needs an explicit row count, so derive it from the real
    # duration: every sampled frame must land on the sheet the reviewer looks at.
    probe = ffprobe(media)
    duration = float((probe.get("format") or {}).get("duration") or 0.0) if probe.get("ok") else 0.0
    frames = max(1, int(math.ceil(duration * fps)))
    rows = max(1, int(math.ceil(frames / columns)))
    argv = [require_ffmpeg(), "-y", "-i", str(media),
            "-vf", f"fps={fps},scale=240:-1,tile={columns}x{rows}",
            "-frames:v", "1", str(sheet)]
    completed = _run(argv, timeout=900)
    return {
        "status": "OK" if completed.returncode == 0 and sheet.is_file() else "FFMPEG_FAILED",
        "path": str(sheet), "sha256": sha256_file(sheet), "fps": fps, "columns": columns,
        "rows": rows, "sampled_frames": frames, "duration_seconds": round(duration, 3),
        "exit_code": completed.returncode, "stderr_tail": (completed.stderr or "")[-600:],
        "argv": [str(item) for item in argv],
    }


# --------------------------------------------------------------------------- #
# reroll requests in the shape tools/reroll_cost_guard.py consumes
# --------------------------------------------------------------------------- #
def redo_already_used(p: Any, episode: str, unit_id: str, reroll_number: int) -> str | None:
    """Why this unit's one paid redo is already spent (None = it is still available)."""
    media = Path(p.video_media)
    for name in (f"{unit_id}.mp4", f"{episode}-{unit_id}.mp4"):
        parked = sorted(media.glob(f"_superseded_*/{name}")) if media.is_dir() else []
        if parked:
            return f"ONE_PAID_REDO_PER_UNIT_USED:SUPERSEDED_CLIP:{parked[0]}"
    wave = read_json(Path(p.preprod_reports) / f"{episode}_S6_WAVE_STATE.json", {}) or {}
    if unit_id in (wave.get("q2_auto_redo") or {}):
        return "ONE_PAID_REDO_PER_UNIT_USED:Q2_AUTO_REDO (S6_WAVE_STATE.q2_auto_redo)"
    if reroll_number > 1:
        return f"ONE_PAID_REDO_PER_UNIT_USED:REROLL_LEDGER_SUBMITTED_{reroll_number - 1}"
    return None


def build_reroll_requests(episode: str, rejected: list[dict[str, Any]],
                          total_paid_tasks: int) -> dict[str, Any]:
    p = QaPaths(episode)
    reroll_ledger = engine_module("reroll_cost_guard")
    ledger = read_json(p.reroll_ledger, {"schema": "nalu.reroll_ledger.v1",
                                         "episode": episode, "events": []})
    requests: list[dict[str, Any]] = []
    not_executable: list[dict[str, Any]] = []
    recorded_at = now()
    for row in rejected:
        unit_id = row["unit_id"]
        reason = row["primary_reason"]
        failure_class = row.get("failure_class", "CANDIDATE_QA_FAILURE")
        # Counted by the guard's own reader so the ordinal here and the ordinal
        # the guard recomputes from the same ledger can never disagree.
        reroll_number = reroll_ledger.reroll_number_for(ledger, unit_id)
        # Owner policy (CLAUDE_CODE_PRODUCTION §5): one paid redo per unit, whoever did it.  A unit already
        # redone gets no new request -- re-asking every S6 pass is what left device 0080 E05 looping at
        # POST_GENERATION_QA_PARTIAL_18_OF_20 (the engine never executes a post-gen reroll itself).
        used = redo_already_used(p, episode, unit_id, reroll_number)
        if used:
            not_executable.append({"unit_id": unit_id, "failure_reason": reason,
                                   "all_reasons": row.get("reasons") or [],
                                   "why_not_executed": used,
                                   "next": "default acceptance (§5): record the order in postgen_orders_needed"})
            continue
        out = p.qa_root / "reroll" / f"{unit_id}_reroll_cost_guard.json"
        argv = [str(VENV), str(ENGINE / "tools/reroll_cost_guard.py"),
                "--policy", str(REROLL_POLICY), "--ledger", str(p.reroll_ledger),
                "--shot-id", unit_id, "--reroll-number", str(reroll_number),
                "--failure-tier", "BLOCK",
                "--failure-reason", reason,
                "--failure-class", row.get("failure_class", "CANDIDATE_QA_FAILURE"),
                "--total-paid-tasks", str(total_paid_tasks),
                "--out", str(out)]
        requests.append({
            "shot_id": unit_id,
            "unit_id": unit_id,
            "reroll_number": reroll_number,
            "failure_tier": "BLOCK",
            "failure_reason": reason,
            "required_prompt_change": required_prompt_change_for(reason),
            "identical_prompt_reroll_allowed": required_prompt_change_for(reason) is None,
            "failure_class": failure_class,
            "total_paid_tasks": total_paid_tasks,
            "all_reasons": row.get("reasons") or [],
            "guard_argv": argv,
            "guard_command": " ".join(argv),
            "guard_out": str(out),
            "policy": str(REROLL_POLICY),
            "rule": "a reroll runs only on a PASS_* status from this guard AND a fresh "
                    "nalu_budget_ledger.py --check inside the 8000-credit cap",
            "executed_by": ("NOT_THE_ENGINE: post-generation QA never submits.  A controlled redo is the agent "
                            "parking the clip (video/<unit>.mp4 -> video/_superseded_<tag>/) and rerunning S6; "
                            "otherwise record the default acceptance in postgen_orders_needed"),
        })
    # Record the requests in the ledger the guard reads.  Outcome REQUESTED,
    # not SUBMITTED: this builder decides what to ask for and never POSTs, and
    # the guard only counts SUBMITTED / COMPLETED toward the episode budget, so
    # an unspent request must not consume it.  Without this write the events
    # list stayed empty forever and every reroll read as the first one.
    already = {(str(e.get("shot_id") or ""), e.get("reroll_number")) for e in ledger.get("events") or []
               if str(e.get("outcome") or "").upper() == "REQUESTED"}
    for request in requests:
        if (request["unit_id"], request["reroll_number"]) in already:
            continue   # same request as the previous S6 pass: do not grow the ledger every run
        reroll_ledger.record_reroll_event(
            ledger,
            shot_id=request["unit_id"],
            reroll_number=request["reroll_number"],
            failure_reason=request["failure_reason"],
            failure_class=request["failure_class"],
            outcome="REQUESTED",
            recorded_at=recorded_at,
            extra={"episode": episode, "guard_out": request["guard_out"], "tool_id": TOOL_ID},
        )
    payload = {
        "schema": "nalu.reroll_request_list.v1",
        "episode": episode,
        "recorded_at": recorded_at,
        "recorded_by": TOOL_ID,
        "gate_id": "GIGGLE-REROLL-COST-GUARD",
        "guard": str(ENGINE / "tools/reroll_cost_guard.py"),
        "policy": str(REROLL_POLICY),
        "ledger": str(p.reroll_ledger),
        "total_paid_tasks": total_paid_tasks,
        "request_count": len(requests),
        "requests": requests,
        "not_executable_count": len(not_executable),
        "not_executable": not_executable,
    }
    write_json(p.reroll_requests, payload)
    write_json(p.reroll_ledger, ledger)
    return payload


# --------------------------------------------------------------------------- #
# the runner
# --------------------------------------------------------------------------- #
def run_scope_gate(episode: str, out: Path) -> dict[str, Any]:
    argv = [VENV, ENGINE / "tools/post_generation_qa_scope_gate.py",
            "--episode", episode, "--out", out]
    for check in (*ALLOWED_TECHNICAL, *ALLOWED_BASIC_PLOT, *ALLOWED_COMBAT):
        argv += ["--check", check]
    completed = _run(argv, timeout=300)
    return {"exit_code": completed.returncode, "report": str(out),
            "status": (read_json(out, {}) or {}).get("status"),
            "stdout": (completed.stdout or "").strip()[-800:]}


def unit_media(episode: str, unit_id: str) -> Path:
    p = QaPaths(episode)
    for candidate in (p.video_media / f"{unit_id}.mp4",
                      p.video_media / f"{episode}-{unit_id}.mp4"):
        if candidate.is_file():
            return candidate
    matches = sorted(p.video_media.glob(f"*{unit_id}*.mp4")) if p.video_media.is_dir() else []
    return matches[0] if matches else p.video_media / f"{unit_id}.mp4"


def run(episode: str, *, review_path: Path | None = None,
        units: list[str] | None = None, language: str = "zh", remeasure: bool = False) -> dict[str, Any]:
    if POSTGEN_POLICY_ERROR:
        raise ValueError(POSTGEN_POLICY_ERROR)
    p = QaPaths(episode)
    exp = Expectations(episode)
    plot_items = {row["unit_id"]: row for row in exp.unit_plot_items()}
    wanted = [uid for uid in sorted(plot_items) if not units or uid in set(units)]

    scope = run_scope_gate(episode, p.postgen_dir / f"{episode}_POST_GENERATION_QA_SCOPE.json")
    h3_resolution = episode_h3_resolution(episode)
    frame_aspect = episode_frame_aspect(episode)  # None = portrait (unchanged)

    import unit_voice_consistency as _uvc
    # E01+ since 2026-11-23; an episode whose post-gen QA already ran advisory stays advisory (sticky record)
    voice_check_active = _uvc.enforced_for(episode, p.postgen_dir)
    voice_cast = (read_json(p.voice_cast, {}) or {}) if voice_check_active else {}
    name_to_id = exp.character_name_to_id() if voice_check_active else {}
    # before VOICE_TIMBRE_LOCK's active episode the same free measurement still runs, advisory only, for the
    # VOICE_GENDER_MISMATCH flag (2026-11-20: JA-01 E02 had no voice check at all)
    gender_cast = voice_cast if voice_check_active else (read_json(p.voice_cast, {}) or {})
    gender_names = name_to_id if voice_check_active else (exp.character_name_to_id() if gender_cast else {})

    plot_by_unit: dict[str, dict[str, Any]] = {}
    submitted = read_json(review_path) if review_path else None
    if submitted:
        if submitted.get("kind") != "post_gen_plot":
            raise SystemExit(f"not a post_gen_plot review: {review_path}")
        if (submitted.get("validation") or {}).get("status") != "PASS":
            raise SystemExit(f"review did not validate: {review_path}")
        for item in submitted.get("items") or []:
            plot_by_unit[item["item_id"]] = item

    def measure(unit_id: str) -> dict[str, Any]:
        """The three free measurers of ONE unit — independent of every other unit."""
        item = plot_items[unit_id]
        expectations = item["expectations"]
        media = unit_media(episode, unit_id)
        out_dir = p.postgen_dir / unit_id
        out_dir.mkdir(parents=True, exist_ok=True)
        media_sha = sha256_file(media)
        fingerprint = measurement_fingerprint(media_sha, expectations, language=language, policy=POSTGEN_POLICY,
                                             pacing=pacing_policy(episode),
                                             voice_cast=voice_cast if voice_check_active else None)
        if not remeasure:
            reused = reuse_measurement(out_dir / f"{unit_id}_POST_GENERATION_QA.json", fingerprint)
            if reused is not None:
                reused["measurement_fingerprint"] = fingerprint
                reused["combat"] = (combat_execution(media, out_dir, unit_id)
                                    if is_combat_unit(expectations.get("editorial_shot_ids") or [], exp.shots)
                                    else None)
                return reused
        # nalu D-28: dialogue first — its speech segments make the static-hold measurement
        # speech-aware (a held frame under a spoken line is not an unmotivated static hold).
        dialogue = dialogue_check(unit_id, media,
                                  expectations.get("expected_dialogue") or [], out_dir, language=language)
        technical = technical_checks(unit_id, media,
                                     expectations.get("duration_seconds"), out_dir,
                                     designed_shot_count=len(expectations.get("editorial_shot_ids") or []) or 1,
                                     pacing=pacing_policy(episode),
                                     asr_segments=dialogue.get("segments") or None,
                                     h3_resolution=h3_resolution, **({"aspect": frame_aspect} if frame_aspect else {}))
        sheet = contact_sheet(unit_id, media, out_dir)
        # SUPERVISOR_ORDERS seq=29 规则 6: realised cps from the SAME ASR segments vs the director's
        # per-shot target — MINOR is recorded, BLOCKER joins the reroll flow (no new capture, no new gate).
        import speech_rate_check as _src
        speech_rate = _src.measure_unit(unit_id, _rate_segments(media, dialogue.get("segments") or [], language),
                                        expectations.get("expected_dialogue") or [],
                                        _src.shot_targets(exp.contract, language), language=language)
        write_json(out_dir / f"{unit_id}_speech_rate.json", speech_rate)
        # VOICE_TIMBRE_LOCK (Roger 2026-09-28; E01+ since 2026-11-23): the speaker's F0 on this unit's own ASR
        # segments against the voice_cast band — the final-cut voice_distinctness measurement,
        # moved to the unit so a drifting voice is rerolled here instead of shipped.
        voice = None
        if voice_check_active:
            voice = _uvc.check_unit(unit_id, media, dialogue.get("segments") or [],
                                    expectations.get("expected_dialogue") or [], voice_cast, name_to_id,
                                    language=language)
            write_json(out_dir / f"{unit_id}_voice_consistency.json", voice)
        elif gender_cast and (expectations.get("expected_dialogue") or []):
            try:
                probe = _uvc.check_unit(unit_id, media, dialogue.get("segments") or [],
                                        expectations.get("expected_dialogue") or [], gender_cast, gender_names,
                                        language=language)
                voice = {**{k: probe.get(k) for k in ("schema", "unit_id", "speakers", "gender_flags")},
                         "status": "ADVISORY_ONLY", "failures": [], "unverified": [],
                         "failures_not_enforced": probe.get("failures") or []}
                write_json(out_dir / f"{unit_id}_voice_consistency.json", voice)
            except Exception as exc:  # noqa: BLE001 - advisory measurement never blocks
                voice = {"status": "ADVISORY_ONLY", "failures": [], "error": f"{type(exc).__name__}: {str(exc)[:160]}"}
        combat = (combat_execution(media, out_dir, unit_id)
                  if is_combat_unit(expectations.get("editorial_shot_ids") or [], exp.shots) else None)
        return {"media": media, "media_sha256": media_sha, "measurement_fingerprint": fingerprint,
                "technical": technical, "dialogue": dialogue, "sheet": sheet, "speech_rate": speech_rate,
                "voice": voice, "combat": combat, "reused_from": None}

    try:
        engine_module("run_regression_ci")   # import once, before the pool
    except Exception:  # noqa: BLE001 — technical_checks records the failure per unit
        pass
    measured = parallel_map(measure, wanted)
    review_sha = sha256_file(review_path) if review_path else None
    sent = {str(t.get("unit_id") or t.get("task_key")): t for t in (read_json(
        p.preprod / f"{episode}_VIDEO_TRANSACTION_MANIFEST_V1.json", {}) or {}).get("tasks") or []}

    rows: list[dict[str, Any]] = []
    for unit_id in wanted:
        media = measured[unit_id]["media"]
        media_sha = measured[unit_id]["media_sha256"]
        technical = measured[unit_id]["technical"]
        dialogue = measured[unit_id]["dialogue"]
        sheet = measured[unit_id]["sheet"]
        out_dir = p.postgen_dir / unit_id

        plot = plot_by_unit.get(unit_id)
        plot_checks: dict[str, Any] = {}
        plot_failures: list[str] = []
        plot_status = "REVIEWED"
        if plot is None:
            plot_checks, plot_failures, plot_status = missing_plot_review_checks(POSTGEN_POLICY)
        else:
            answers = plot.get("answers") or {}
            # When the contract's declared outcome evidence shot sits in a
            # later unit, "action_outcome_visible" does not apply to this one:
            # the unit's beat is the action phase, not the result.  The reviewer
            # correctly saw the outcome is not here; the question was wrong.
            plot_item_expectations = plot_items.get(unit_id, {}).get("expectations") or {}
            evidence_in_unit = plot_item_expectations.get("action_outcome_evidence_in_unit")
            overrides = {}
            if evidence_in_unit is False and "action_outcome_visible" in answers:
                overrides["action_outcome_visible"] = "NOT_APPLICABLE"
            filtered_defects = [
                d for d in (plot.get("defects") or [])
                if not (str(d.get("code")) == "ACTION_OUTCOME_NOT_VISIBLE_IN_UNIT"
                        and evidence_in_unit is False)
            ]
            for name in ALLOWED_BASIC_PLOT:
                answer = str(overrides.get(name, answers.get(name) or "MISSING"))
                ok = answer in {"PASS", "NOT_APPLICABLE"}
                plot_checks[name] = {
                    "check": name, "status": "PASS" if ok else "FAIL",
                    "reviewer_answer": answer, "reviewer": REVIEWER_ID,
                    "review_method": REVIEW_METHOD}
                if not ok:
                    plot_failures.append(f"{name}:{answer}")
            for defect in filtered_defects:
                if str(defect.get("severity")) in {"P0", "P1"}:
                    plot_failures.append(f"PLOT_DEFECT_{defect.get('severity')}:"
                                         f"{defect.get('code')}")

        reasons = list(technical["failures"])
        if dialogue["status"] != "PASS":
            reasons.extend(f"dialogue:{value}" for value in dialogue["failures"])
        speech_rate = measured[unit_id].get("speech_rate") or {}
        # Prompt/contract QA is the strong pre-submit gate. In the final
        # generated-media pass, speech-rate deviations are advisory; objective
        # media and ASR failures above remain hard failures.
        if speech_rate.get("tier") == "BLOCKER":
            if POSTGEN_PROFILE == "STRICT":
                reasons.append(f"dialogue:{speech_rate['code']}:{speech_rate.get('ratio')}")
            else:
                speech_rate = dict(speech_rate, tier="ADVISORY",
                                   original_tier="BLOCKER",
                                   policy="WEAK_POSTGEN_SPEECH_RATE_ADVISORY")
        reasons.extend(plot_failures)
        combat = measured[unit_id].get("combat")
        if combat and combat.get("status") == "FAIL":
            reasons.extend(f"combat_execution:{code}:{combat.get('longest_still_seconds')}s"
                           for code in combat.get("reasons") or ["COMBAT_TABLEAU_STILL"])
        voice = _uvc.confirm_failures(measured[unit_id].get("voice"), media, sent.get(unit_id))
        if voice and voice.get("status") == "FAIL":
            reasons.extend(f"voice:{value}" for value in voice.get("failures") or [])
        verdict = "ADMIT" if not reasons else "REJECT"
        failure_class = ("CANDIDATE_TECHNICAL_FAILURE" if technical["failures"]
                         else "CANDIDATE_QA_FAILURE")

        record = {
            "schema": "nalu.post_generation_unit_qa.v1",
            "episode": episode, "unit_id": unit_id,
            "media_path": str(media), "media_sha256": media_sha,
            "verdict": verdict,
            "reasons": reasons,
            "primary_reason": reasons[0] if reasons else None,
            "failure_class": failure_class,
            "technical_qa": {
                # the honest status name the Q2 admission gate demands of a video:
                # technical measurement is never a content pass.
                "status": ("TECHNICAL_PASS_CONTENT_UNREVIEWED"
                           if technical["status"] == "PASS" else "TECHNICAL_FAIL"),
                "reviewed_asset_sha256": media_sha,
                "measured_by": TOOL_ID,
                "allowed_scope": "TECHNICAL_AND_BASIC_PLOT_ONLY",
                "checks": technical["checks"],
                "supporting_measurements": technical["supporting"],
                "failures": technical["failures"],
            },
            "dialogue_qa": dialogue,
            "speech_rate_qa": speech_rate,
            # None = check not active for this episode (VOICE_TIMBRE_LOCK active_from_episode);
            # UNVERIFIED is recorded as an advisory, never as a pass.
            "voice_consistency_qa": voice,
            # Roger 2026-11-07: None = not a COMBAT unit; NOT_MEASURED = pose backend missing (plot review decides)
            "combat_execution_qa": combat,
            "advisories": list(dialogue.get("advisories") or [])
                          + ([f"{speech_rate['code']}:{speech_rate.get('ratio')}" ] if speech_rate.get("tier") in {"MINOR", "ADVISORY"} else [])
                          + ([f"voice:UNVERIFIED:{value}" for value in voice.get("unverified") or []]
                             if voice and voice.get("status") == "UNVERIFIED" else [])
                          + [f"voice:{value}" for value in (voice or {}).get("gender_flags") or []]
                          + ([f"combat_execution:NOT_MEASURED:{combat.get('reason')}"]
                             if combat and combat.get("status") == "NOT_MEASURED" else []),
            "postgen_profile": POSTGEN_PROFILE,
            "postgen_policy": POSTGEN_POLICY,
            "basic_plot_qa": {
                "status": plot_status,
                "checks": plot_checks, "failures": plot_failures,
                "reviewer": REVIEWER_ID if plot else None,
                "review_method": REVIEW_METHOD if plot else None,
                "review_file": str(review_path) if review_path else None,
                "review_file_sha256": review_sha,
                "contact_sheet": sheet,
                "observation": (plot or {}).get("observation"),
                "defects": (plot or {}).get("defects") or [],
            },
            "measurement_fingerprint": measured[unit_id].get("measurement_fingerprint"),
            "measurement_reuse": ({"reused": True, **measured[unit_id]["reused_from"]}
                                  if measured[unit_id].get("reused_from") else {"reused": False}),
            "recorded_at": now(), "recorded_by": TOOL_ID,
        }
        write_json(out_dir / f"{unit_id}_POST_GENERATION_QA.json", record)
        rows.append(record)

    # nalu D-72: order-keyed acceptance of post-generation QA rejects (SUPERVISOR_ORDERS seq=31/40,
    # Roger option C).  The S5 Q1 overlay (nalu_pipeline.apply_roger_q1_acceptance) and the S7 final-cut
    # mechanism (roger_gate_acceptance.py) had no S6 counterpart, so a by-design reject here could only be
    # cleared by spending credits on a reroll that cannot converge (E07 VU-001/015/018: two takes, the
    # provider will not deliver a 2-3 character line at the directed 5 字/秒).  The measurement KEEPS its
    # REJECT row and its evidence; what changes is that a reject whose every reason an active Roger order
    # names, bound to THIS media sha256, is admitted as ADMITTED_BY_LINE_OWNER_ORDER.  Never self-issued:
    # no order, an unbound order, a different sha or one extra reason → the unit stays rejected.
    acceptance = apply_roger_postgen_acceptance(episode, rows, p.postgen_dir)
    # §5 default terms recorded by the engine itself (device 1101 E27 2026-11-25: 18 hand-written orders): a content
    # reject whose one paid redo is already spent is admitted on the default terms, its REJECT evidence kept
    engine_default = apply_engine_default_postgen_acceptance(episode, rows, p.postgen_dir, acceptance)

    # episode-level boundary acceptance across the downloaded units
    boundary = run_media_boundary(episode, rows)

    rejected = [{"unit_id": row["unit_id"], "primary_reason": row["primary_reason"],
                 "reasons": row["reasons"], "failure_class": row["failure_class"]}
                for row in rows if row["verdict"] == "REJECT"]
    rerolls = build_reroll_requests(episode, rejected, total_paid_tasks=len(plot_items))

    admitted = [row for row in rows if row["verdict"] == "ADMIT"]
    summary = {
        "schema": "nalu.post_generation_qa_summary.v1",
        "episode": episode,
        "recorded_at": now(), "recorded_by": TOOL_ID,
        "scope_gate": scope,
        "allowed_technical_checks": list(ALLOWED_TECHNICAL),
        "allowed_basic_plot_checks": list(ALLOWED_BASIC_PLOT),
        "forbidden_checks_computed": [],
        "basic_plot_review": {
            "required": True,
            "review_file": str(review_path) if review_path else None,
            "reviewer": REVIEWER_ID,
            "review_method": REVIEW_METHOD,
            "present": bool(submitted),
        },
        "media_boundary_acceptance": boundary,
        "unit_count": len(rows),
        "measured_unit_count": sum(1 for row in rows if not row["measurement_reuse"]["reused"]),
        "reused_measurement_count": sum(1 for row in rows if row["measurement_reuse"]["reused"]),
        "measurement_policy": "INCREMENTAL_BY_CLIP_SHA256 (K129); --remeasure forces a full re-measure",
        "admitted_count": len(admitted),
        "rejected_count": len(rejected),
        "status": ("ADMIT_ALL" if rows and not rejected
                   else f"PARTIAL_{len(admitted)}_OF_{len(rows)}" if rows else "NO_UNITS"),
        "admitted_unit_ids": [row["unit_id"] for row in admitted],
        "rejected_unit_ids": [row["unit_id"] for row in rejected],
        "units": [{"unit_id": row["unit_id"], "verdict": row["verdict"],
                   "reasons": row["reasons"][:6],
                   "technical_status": row["technical_qa"]["status"],
                   "dialogue_status": row["dialogue_qa"]["status"],
                   "record": str(p.postgen_dir / row["unit_id"]
                                 / f"{row['unit_id']}_POST_GENERATION_QA.json")}
                  for row in rows],
        "roger_gate_acceptance": acceptance,
        "engine_default_acceptance": engine_default,
        "reroll_requests": str(p.reroll_requests),
        "reroll_request_count": rerolls["request_count"],
        "reroll_not_executable": rerolls.get("not_executable") or [],
    }
    needed = acceptance.get("orders_needed") or []
    if needed:
        why_no_redo = {r["unit_id"]: r["why_not_executed"] for r in rerolls.get("not_executable") or []}
        for row in needed:
            row["reroll"] = (f"NOT_EXECUTABLE:{why_no_redo[row['unit_id']]}" if row["unit_id"] in why_no_redo
                             else "AVAILABLE_ONCE: controlled redo (park the clip, rerun S6) or record the order")
        summary["postgen_orders_needed"] = needed
        summary["postgen_record_hint"] = acceptance.get("record_hint")
    import speech_rate_check as _src
    summary["speech_rate_episode"] = _src.episode_summary([row.get("speech_rate_qa") or {} for row in rows],
                                                          language)
    summary["speech_rate_episode"]["reroll_rule"] = "规则 6：SPEECH_RATE 重做时提示词必须换表演指令（performance），不许只把字/秒数字改大"
    out = write_json(p.postgen_dir / f"{episode}_POST_GENERATION_QA_SUMMARY.json", summary)
    summary["_written_to"] = str(out)
    return summary


def run_media_boundary(episode: str, rows: list[dict[str, Any]]) -> dict[str, Any]:
    """tools/media_boundary_acceptance.py over the downloaded units."""
    p = QaPaths(episode)
    exp = Expectations(episode)
    grouped = p.preprod / f"{episode}_GROUPED_SEEDANCE_MANIFEST_V1.json"
    present = [row for row in rows if Path(row["media_path"]).is_file()]
    if not present or not grouped.is_file():
        return {"status": "NOT_RUN",
                "reason": ("NO_DOWNLOADED_MEDIA" if not present
                           else f"GROUPED_MANIFEST_MISSING:{grouped}"),
                "tool": str(ENGINE / "tools/media_boundary_acceptance.py")}
    media_map = p.postgen_dir / f"{episode}_MEDIA_MAP.json"
    units = {row["unit_id"]: row for row in exp.grouping_units.values()}
    write_json(media_map, {"schema": "qingshan.media_map.v1", "episode": episode,
                           "rows": [{"unit_id": row["unit_id"],
                                     "media_path": row["media_path"],
                                     "planned_duration_seconds":
                                         (units.get(row["unit_id"]) or {}).get("duration_seconds")}
                                    for row in present]})
    out_dir = p.postgen_dir / "media_boundary"
    completed = _run([VENV, ENGINE / "tools/media_boundary_acceptance.py",
                      "--media-map", media_map, "--grouped-manifest", grouped,
                      "--out-dir", out_dir])
    report = read_json(out_dir / "MEDIA_BOUNDARY_ACCEPTANCE_REPORT.json", {}) or {}
    return {"status": report.get("status", "NOT_RUN"), "exit_code": completed.returncode,
            "report": str(out_dir / "MEDIA_BOUNDARY_ACCEPTANCE_REPORT.json"),
            "boundary_count": report.get("boundary_count"),
            "failures": (report.get("failures") or [])[:8],
            "stderr_tail": (completed.stderr or "")[-600:]}


def materialise_plot(episode: str, submitted: dict[str, Any],
                     submitted_path: Path) -> dict[str, Any]:
    """Called by vlm_review_protocol.submit for kind=post_gen_plot."""
    return run(episode, review_path=submitted_path)


def route_status(episode: str) -> dict[str, Any]:
    p = QaPaths(episode)
    exp = Expectations(episode)
    media = sorted(p.video_media.glob("*.mp4")) if p.video_media.is_dir() else []
    try:
        __import__("faster_whisper")
        asr = True
    except Exception:  # noqa: BLE001
        asr = False
    return {
        "runner": f"{__file__} run --episode {episode} [--review <submitted review>]",
        "scope_gate": str(ENGINE / "tools/post_generation_qa_scope_gate.py"),
        "allowed_technical_checks": list(ALLOWED_TECHNICAL),
        "allowed_basic_plot_checks": list(ALLOWED_BASIC_PLOT),
        "measurers": {
            "ffprobe": require_ffprobe(), "ffmpeg": require_ffmpeg(),
            "black_frame": "run_regression_ci.pure_black_frame_stats",
            "freeze": "run_regression_ci.freeze_stats + static_hold_stats",
            "frame_rate_cadence": str(ENGINE / "tools/frame_cadence_audit.py"),
            "source_brightness_jump": str(ENGINE / "tools/source_brightness_jump_audit.py"),
            "media_boundary_acceptance": str(ENGINE / "tools/media_boundary_acceptance.py"),
            "asr_dialogue": str(ENGINE / "tools/source_video_dialogue_gate.py"),
        },
        "dialogue_policy": str(DIALOGUE_QA_POLICY),
        "dialogue_policy_present": DIALOGUE_QA_POLICY.is_file(),
        "faster_whisper_available": asr,
        "ffmpeg_present": Path(require_ffmpeg()).is_file(),
        "ffprobe_present": Path(require_ffprobe()).is_file(),
        "units_expected": len(exp.grouping_units),
        "unit_media_on_disk": len(media),
        "reroll_guard": str(ENGINE / "tools/reroll_cost_guard.py"),
        "reroll_policy": str(REROLL_POLICY),
        "summary": str(p.postgen_dir / f"{episode}_POST_GENERATION_QA_SUMMARY.json"),
    }



POSTGEN_GATE_ID = "POST-GENERATION-QA-ADMISSION"


def _acceptance_detector(unit_id: str, reason: str) -> str:
    """Stable detector name for an order: "<unit>:<reason without its measured value>".

    A reason carries the measurement ("dialogue:SPEECH_RATE_UNDER_TARGET_BLOCKER:0.556") and the value
    changes with every take, so the order names the code and the sha binding does the pinning."""
    text = str(reason)
    head, _, tail = text.rpartition(":")
    if head and tail:
        try:
            float(tail)
            text = head
        except ValueError:
            pass
    return f"{unit_id}:{text}"


#: Spellings device agents give the post-generation gate (normalised by roger_gate_acceptance.normalize_gate_id).
#: The contract never named POST-GENERATION-QA-ADMISSION, so orders were recorded under the blocker text
#: (``POST_GENERATION_QA_PARTIAL_18_OF_20``), the check name (``freeze``) or the Q2 gate (device 0080 E05,
#: 2026-11-21: seq=62 for VU-012/VU-015 freeze never matched and S6 dead-ended).  The sha binding stays exact.
POSTGEN_GATE_ALIASES = frozenset({
    "POST-GENERATION-QA-ADMISSION", "POST-GENERATION-QA", "POST-GENERATION-QA-SCOPE", "POSTGEN-QA",
    "POST-GEN-QA", "POSTGEN", "POSTGEN-QA-ADMISSION", "POST-GEN-QA-ADMISSION", "POSTGEN-ADMISSION",
    "S6-POST-GENERATION-QA", "S6-POSTGEN-QA", "S6-QA", "POST-GEN-PLOT", "POST-GEN-PLOT-QA",
    "VIDEO-Q2-ASSEMBLY-ADMISSION", "FREEZE", "FREEZE-QA", "VIDEO-FREEZE", "POST-GENERATION-FREEZE",
})
_POSTGEN_TOKEN_SYNONYMS = {"FROZEN": "FREEZE", "FREEZE-FRAME": "FREEZE", "FROZEN-FRAME": "FREEZE",
                           "FREEZE-QA": "FREEZE", "FREEZE-DETECTION": "FREEZE", "STATIC-FREEZE": "FREEZE",
                           "VIDEO-FREEZE": "FREEZE", "FROZEN-RUN": "FREEZE", "FROZEN-RUNS": "FREEZE"}
_POSTGEN_STATUS_TOKENS = frozenset({"FAIL", "FAILED", "REJECT", "REJECTED", "BLOCK", "BLOCKED"})
_POSTGEN_UNIT_RE = re.compile(r"^(?:E\d+-)?[A-Z]{1,4}-?\d+[A-Z]?\d*$")
_POSTGEN_VALUE_RE = re.compile(r"^-?\d+(?:\.\d+)?(?:S|LU|PX|%)?$")


def postgen_gate_matches(gate_id: Any) -> bool:
    """Is ``gate_id`` a spelling of the post-generation QA gate (alias set or the PARTIAL_N_OF_M blocker)?"""
    import roger_gate_acceptance as _rga
    norm = _rga.normalize_gate_id(gate_id)
    return norm in POSTGEN_GATE_ALIASES or norm.startswith("POST-GENERATION-QA")


def _postgen_short_unit(unit_id: str) -> str:
    return re.sub(r"^E\d+-", "", str(unit_id).strip().upper())


def _postgen_tokens(text: str) -> frozenset[str]:
    out: set[str] = set()
    for part in str(text).split(":"):
        tok = part.strip().upper().replace("_", "-")
        if not tok or tok in _POSTGEN_STATUS_TOKENS or _POSTGEN_VALUE_RE.match(tok):
            continue
        out.add(_POSTGEN_TOKEN_SYNONYMS.get(tok, tok))
    return frozenset(out)


def postgen_detector_covers(detector: Any, unit_id: str, reason: str) -> bool:
    """Does one order detector name one post-generation reject reason of ``unit_id``?

    Accepted shapes (the order's sha binding pins the exact clip, so the detector only has to NAME the
    failure): the canonical ``<unit>:<reason without value>`` (``E05-VU-012:freeze:FAIL``), the short unit
    (``VU-012:freeze``), any case / ``_`` vs ``-``, the reason without unit (``freeze``), ``FROZEN`` for
    ``freeze``, or ``<unit>:<post-gen gate id>`` as the unit's whole post-gen gate.  A detector naming another
    unit or another check never covers."""
    d = str(detector or "").strip()
    if not d:
        return False
    if d == _acceptance_detector(unit_id, reason):
        return True
    parts = [x.strip() for x in d.split(":")]
    head = parts[0].upper().replace("_", "-")
    if len(parts) > 1 and _POSTGEN_UNIT_RE.match(head):
        if _postgen_short_unit(head) != _postgen_short_unit(unit_id):
            return False
        parts = parts[1:]
    rest = ":".join(parts)
    if postgen_gate_matches(rest) and _rga_norm(rest) not in {"FREEZE", "FREEZE-QA", "VIDEO-FREEZE"}:
        return True
    td = _postgen_tokens(rest)
    return bool(td) and td <= _postgen_tokens(reason)


def _rga_norm(value: Any) -> str:
    import roger_gate_acceptance as _rga
    return _rga.normalize_gate_id(value)


def _postgen_orders() -> tuple[list[dict[str, Any]], dict[str, Any], str, Path]:
    import roger_gate_acceptance as _rga
    orders_path = Path(os.environ.get("NALU_SUPERVISOR_ORDERS_PATH") or
                       (ENGINE / "workflow/claude_writer_agent/SUPERVISOR_ORDERS.json"))
    try:
        expected_latest_seq = int(os.environ.get("NALU_LATEST_ORDER_SEQ") or 0)
    except ValueError:
        expected_latest_seq = 0
    issuer = str(os.environ.get("NALU_LINE_OWNER_ID") or "Roger")
    orders, inbox = _rga.gate_acceptance_orders(orders_path, expected_latest_seq=expected_latest_seq,
                                                engine_root=ENGINE, expected_issuer=issuer)
    if not os.environ.get("NALU_SUPERVISOR_ORDERS_PATH"):
        inbox["orders_path_source"] = "DEFAULT_INSIDE_ENGINE (NALU_SUPERVISOR_ORDERS_PATH not set)"
    return orders, inbox, issuer, orders_path


def find_postgen_acceptance(orders: list[dict[str, Any]], *, episode: str, unit_id: str, media_sha: str,
                            reasons: list[str], issuer: str) -> tuple[dict[str, Any] | None, dict[str, Any]]:
    """The newest order that admits this rejected unit, plus how it matched or, per order, why not."""
    import roger_gate_acceptance as _rga
    info: dict[str, Any] = {"unit_id": unit_id, "media_sha256": media_sha, "reasons": list(reasons)}
    candidates: list[dict[str, Any]] = []
    short = _postgen_short_unit(unit_id)
    for row in sorted(orders, key=lambda r: -int(r.get("seq") or 0)):
        dec = row.get("decision") or {}
        gid = dec.get("gate_id")
        gate_ok = postgen_gate_matches(gid)
        detectors = [str(x) for x in dec.get("detectors") or [] if str(x)]
        shas = _rga.bound_shas(dec)
        relevant = (str(dec.get("episode") or "") == episode
                    and (gate_ok or media_sha in shas.values()
                         or any(short in _postgen_short_unit(x) for x in detectors)))
        refusal = _rga.acceptance_row_refusal(row, episode=episode,
                                              gate_id=(str(gid) if gate_ok else POSTGEN_GATE_ID),
                                              expected_issuer=issuer, engine_root=ENGINE)
        if refusal:
            if relevant:
                candidates.append({"seq": row.get("seq"), "gate_id": gid, "refused": refusal})
            continue
        # the sha must sit under this unit (full or short id), the plain media_sha256, or a non-unit key
        # (``freeze``, the gate id); a key naming ANOTHER unit never binds this one
        exact_keys = [k for k, v in shas.items() if v == media_sha
                      and (k is None or _postgen_short_unit(k) == short
                           or not _POSTGEN_UNIT_RE.match(str(k).upper().replace("_", "-")))]
        uncovered = [r for r in reasons if not any(postgen_detector_covers(d, unit_id, r) for d in detectors)]
        if exact_keys and not uncovered:
            key = next((k for k in (unit_id, short, None) if k in exact_keys), exact_keys[0])
            info.update(matched_seq=row.get("seq"), media_item_id=key, gate_id_in_order=gid,
                        coverage=("VERBATIM" if all(_acceptance_detector(unit_id, r) in detectors for r in reasons)
                                  else "TOLERANT_NAMING"))
            return row, info
        if not relevant:
            continue
        cand: dict[str, Any] = {"seq": row.get("seq"), "gate_id": gid, "detectors": detectors[:12],
                                "binds_current_sha": bool(exact_keys),
                                "bound_sha256": {("media_sha256" if k is None else k): v[:12]
                                                 for k, v in shas.items()}}
        if not exact_keys:
            cand["refused"] = (f"SHA_NOT_CURRENT: order binds {sorted(v[:12] for v in shas.values()) or 'nothing'}, "
                               f"current clip is {media_sha[:12]} (re-record against the current clip)")
        else:
            cand["refused"] = "DETECTORS_DO_NOT_NAME_REASONS"
            cand["uncovered_reasons"] = uncovered
        candidates.append(cand)
    info["reason"] = ("NO_ORDERS_READ" if not orders
                      else "NO_ORDER_MATCHES_EPISODE_GATE_REASONS_AND_SHA")
    info["candidates"] = candidates[:12]
    return None, info


ENGINE_DEFAULT_ACCEPT_ENV = "NALU_POSTGEN_ENGINE_DEFAULT_ACCEPT"
OWNER_REVIEW_ENV = "NALU_OWNER_REVIEW_REQUIRED"
ENGINE_APPROVER = "engine_default_terms"


def engine_default_acceptance_enabled(environ: dict[str, str] | None = None) -> bool:
    """Off with ``NALU_POSTGEN_ENGINE_DEFAULT_ACCEPT=off`` or when the line restored the owner review
    (``project.owner_review_required: true`` -> the pipeline sets ``NALU_OWNER_REVIEW_REQUIRED=1``)."""
    env = os.environ if environ is None else environ
    if str(env.get(ENGINE_DEFAULT_ACCEPT_ENV) or "").strip().lower() in ("0", "off", "false", "no"):
        return False
    return str(env.get(OWNER_REVIEW_ENV) or "").strip().lower() not in ("1", "true", "yes", "on")


def apply_engine_default_postgen_acceptance(episode: str, rows: list[dict[str, Any]], postgen_dir: Path,
                                            acceptance: dict[str, Any] | None = None,
                                            environ: dict[str, str] | None = None) -> dict[str, Any]:
    """CLAUDE_CODE_PRODUCTION §5, recorded by the engine (line owner 2026-11-20 "never wait"; device 1101 E27
    2026-11-25: the agent hand-wrote default-acceptance orders for 18 voice out-of-band units).

    A still-REJECTED unit is admitted on the default terms only when the policy already leaves nothing else to do:
      * its one paid redo is spent (``redo_already_used``: a superseded take on disk, the Q2 auto-redo record, or a
        submitted reroll in the ledger) -- §5: "已有该单元旧片就不再重做，直接按本节记单接受";
      * its technical QA passed (``TECHNICAL_PASS_CONTENT_UNREVIEWED``): only content reasons (voice band, dialogue,
        speech rate, basic plot, combat) -- a technical failure still needs the line owner's sha-bound order, which
        the Q2 admission gate verifies itself.
    The REJECT row, reasons and evidence stay; the record names the engine and the terms, never a line-owner order.
    A unit whose redo is still available keeps the choice (controlled redo or an order), exactly as before."""
    if not engine_default_acceptance_enabled(environ):
        return {"status": "DISABLED", "accepted_unit_ids": []}
    p = QaPaths(episode)
    reroll_ledger = engine_module("reroll_cost_guard")
    ledger = read_json(p.reroll_ledger, {"schema": "nalu.reroll_ledger.v1", "episode": episode, "events": []})
    accepted: list[dict[str, Any]] = []
    kept: list[dict[str, Any]] = []
    for row in rows:
        if row.get("verdict") != "REJECT":
            continue
        unit_id = row["unit_id"]
        technical = (row.get("technical_qa") or {}).get("status")
        used = redo_already_used(p, episode, unit_id, reroll_ledger.reroll_number_for(ledger, unit_id))
        if technical != "TECHNICAL_PASS_CONTENT_UNREVIEWED" or not used:
            kept.append({"unit_id": unit_id, "why": ("TECHNICAL_FAILURE_NEEDS_LINE_OWNER_ORDER"
                                                     if technical != "TECHNICAL_PASS_CONTENT_UNREVIEWED"
                                                     else "REDO_STILL_AVAILABLE")})
            continue
        reasons = [str(r) for r in row.get("reasons") or [] if str(r)]
        record = {"schema": "nalu.post_generation_engine_default_acceptance.v1", "episode": episode,
                  "unit_id": unit_id, "gate_id": POSTGEN_GATE_ID, "gate_status_kept": "REJECT",
                  "accepted_detectors": sorted({_acceptance_detector(unit_id, r) for r in reasons}),
                  "media_sha256": row.get("media_sha256"), "approved_by": ENGINE_APPROVER,
                  "terms": "CLAUDE_CODE_PRODUCTION §5 默认条款自动接受：质量问题不阻塞连续生产（每单元付费重做最多一次）",
                  "redo_evidence": used, "recorded_at": now(), "recorded_by": TOOL_ID, "self_issued": True,
                  "note": "engine record under the standing default terms; not a line-owner order"}
        row.update({"engine_verdict": "REJECT", "engine_reasons": reasons, "verdict": "ADMIT",
                    "verdict_basis": "MEASURED_REJECT+ENGINE_DEFAULT_TERMS (§5: one paid redo already used)",
                    "reasons": [], "primary_reason": None, "engine_default_acceptance": record})
        write_json(postgen_dir / unit_id / f"{unit_id}_POST_GENERATION_QA.json", row)
        accepted.append(record)
    out: dict[str, Any] = {"status": "APPLIED" if accepted else "NONE",
                           "accepted_unit_ids": [r["unit_id"] for r in accepted], "kept_rejected": kept}
    if accepted:
        write_json(postgen_dir / f"{episode}_ENGINE_DEFAULT_ACCEPTANCE.json", {
            "schema": "nalu.post_generation_engine_default_acceptance_summary.v1", "episode": episode,
            "recorded_at": now(), "recorded_by": TOOL_ID, "accepted": accepted, "kept_rejected": kept})
    if acceptance is not None and accepted:
        done = set(out["accepted_unit_ids"])
        needed = [n for n in acceptance.get("orders_needed") or [] if n.get("unit_id") not in done]
        acceptance["still_rejected_unit_ids"] = [u for u in acceptance.get("still_rejected_unit_ids") or []
                                                 if u not in done]
        if needed:
            acceptance["orders_needed"] = needed
            acceptance["record_hint"] = (
                f"record_supervisor_order.py --episode {episode} --gate-id {POSTGEN_GATE_ID} "
                + " ".join(" ".join(n["record_args"]) for n in needed)
                + " --order ... --context '<unit: reasons, redo count>' --orders <private inbox>"
                "; then rerun S6 (one order, one seq for all units)")
        else:
            acceptance.pop("orders_needed", None)
            acceptance.pop("record_hint", None)
    return out


def apply_roger_postgen_acceptance(episode: str, rows: list[dict[str, Any]],
                                   postgen_dir: Path) -> dict[str, Any]:
    """Admit a REJECTED unit only on an explicit, media-bound line-owner GATE_FAIL_ACCEPTANCE order.

    Mirrors roger_gate_acceptance.py (S7) and nalu_pipeline.apply_roger_q1_acceptance (S5):
      * the order must be active, issued by the line owner, source-receipted, kind GATE_FAIL_ACCEPTANCE,
        this episode, and a post-generation gate spelling (``postgen_gate_matches``: POST-GENERATION-QA-ADMISSION,
        the ``POST_GENERATION_QA_PARTIAL_N_OF_M`` blocker text, ``freeze`` ...);
      * its detectors must name EVERY reason of that unit (``postgen_detector_covers``; a new failure is not
        accepted);
      * it must bind THIS take: some ``media_sha256_by_item`` value (or ``media_sha256``) must equal the measured
        clip sha256 exactly.  An unbound or stale-sha order is refused -- post-generation takes change.
    Inbox read: roger_gate_acceptance.gate_acceptance_orders (a trailing NALU_LATEST_ORDER_SEQ does not hide a
    receipted non-paid acceptance).  Every still-rejected unit gets ``orders_needed`` with the exact
    record_supervisor_order.py arguments and, per order, why it did not match."""
    import roger_gate_acceptance as _rga
    orders, inbox, issuer, orders_path = _postgen_orders()
    accepted: list[dict[str, Any]] = []
    still: list[str] = []
    needed: list[dict[str, Any]] = []
    for row in rows:
        if row.get("verdict") != "REJECT":
            continue
        unit_id = row["unit_id"]
        media_sha = str(row.get("media_sha256") or "")
        reasons = [str(r) for r in row.get("reasons") or [] if str(r)]
        detectors = sorted({_acceptance_detector(unit_id, reason) for reason in reasons})
        order, info = (find_postgen_acceptance(orders, episode=episode, unit_id=unit_id, media_sha=media_sha,
                                               reasons=reasons, issuer=issuer)
                       if reasons and _rga.SHA256_RE.fullmatch(media_sha) else
                       (None, {"unit_id": unit_id, "reason": "NO_REASONS_OR_NO_MEDIA_SHA"}))
        if order is None:
            still.append(unit_id)
            needed.append({**info, "gate_id": POSTGEN_GATE_ID, "detectors": detectors,
                           "media": str(row.get("media_path") or ""),
                           "record_args": ([f"--detector '{d}'" for d in detectors]
                                           + [f"--media {unit_id}={row.get('media_path')}"])})
            continue
        record = _rga.acceptance_record(
            order, episode=episode, gate_id=POSTGEN_GATE_ID, failing=detectors,
            media_sha256=media_sha, media_item_id=info.get("media_item_id"),
            gate_result_path=str(postgen_dir / unit_id / f"{unit_id}_POST_GENERATION_QA.json"))
        record.update({"unit_id": unit_id, "engine_verdict": "REJECT", "engine_reasons": list(reasons),
                       "gate_id_in_order": info.get("gate_id_in_order"), "coverage": info.get("coverage")})
        row.update({"engine_verdict": "REJECT", "engine_reasons": list(reasons),
                    "verdict": "ADMIT", "verdict_basis":
                        "MEASURED_REJECT+LINE_OWNER_ORDER_ACCEPTANCE (roger_gate_acceptance, never self-issued)",
                    "reasons": [], "primary_reason": None, "roger_acceptance": record})
        write_json(postgen_dir / unit_id / f"{unit_id}_POST_GENERATION_QA.json", row)
        accepted.append(record)
    if accepted:
        write_json(postgen_dir / f"{episode}_ROGER_GATE_ACCEPTANCE.json", {
            "schema": "nalu.post_generation_roger_gate_acceptance.v1", "episode": episode,
            "gate_id": POSTGEN_GATE_ID, "recorded_at": now(), "recorded_by": TOOL_ID,
            "orders_path": str(orders_path), "accepted": accepted,
            "still_rejected_unit_ids": still})
    out: dict[str, Any] = {"accepted_unit_ids": [r["unit_id"] for r in accepted], "still_rejected_unit_ids": still,
                           "orders_read": len(orders), "inbox": inbox}
    if needed:
        out["orders_needed"] = needed
        out["record_hint"] = (f"record_supervisor_order.py --episode {episode} --gate-id {POSTGEN_GATE_ID} "
                              + " ".join(" ".join(n["record_args"]) for n in needed)
                              + " --order ... --context '<unit: reasons, redo count>' --orders <private inbox>"
                              "; then rerun S6 (one order, one seq for all units)")
    return out


def main() -> int:
    if POSTGEN_POLICY_ERROR:
        print(json.dumps({"status": "POLICY_INVALID", "error": POSTGEN_POLICY_ERROR}), file=sys.stderr)
        return 2
    print("post_generation_qa_runner effective policy: " + json.dumps(POSTGEN_POLICY), file=sys.stderr)
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    sub = parser.add_subparsers(dest="command", required=True)
    for name in ("scope", "status"):
        sp = sub.add_parser(name)
        sp.add_argument("--episode", required=True)
    for name in ("contact-sheet", "technical"):
        sp = sub.add_parser(name)
        sp.add_argument("--episode", required=True)
        sp.add_argument("--unit", action="append", default=[])
    rn = sub.add_parser("run")
    rn.add_argument("--episode", required=True)
    rn.add_argument("--review", type=Path)
    rn.add_argument("--remeasure", action="store_true",
                    help="measure every unit again even when its clip and inputs are unchanged")
    rn.add_argument("--unit", action="append", default=[])
    rn.add_argument("--language", choices=("zh", "en", "ja", "ko", "es"), default="zh",
                    help="dialogue language resolved by nalu_pipeline (default zh)")
    args = parser.parse_args()

    if args.command == "status":
        print(json.dumps(route_status(args.episode), ensure_ascii=False, indent=2))
        return 0
    if args.command == "scope":
        p = QaPaths(args.episode)
        record = run_scope_gate(args.episode,
                                p.postgen_dir / f"{args.episode}_POST_GENERATION_QA_SCOPE.json")
        print(json.dumps(record, ensure_ascii=False))
        return record["exit_code"]
    if args.command == "contact-sheet":
        p = QaPaths(args.episode)
        exp = Expectations(args.episode)
        wanted = [unit_id for unit_id in sorted(exp.grouping_units)
                  if not args.unit or unit_id in set(args.unit)]
        sheets = parallel_map(lambda unit_id: contact_sheet(
            unit_id, unit_media(args.episode, unit_id), p.postgen_dir / unit_id), wanted)
        out = [{"unit_id": unit_id, **sheets[unit_id]} for unit_id in wanted]
        print(json.dumps({"sheets": out}, ensure_ascii=False, indent=2)[:4000])
        return 0
    if args.command == "technical":
        p = QaPaths(args.episode)
        exp = Expectations(args.episode)
        units = {row["unit_id"]: row for row in exp.unit_plot_items()}
        wanted = [unit_id for unit_id in sorted(units)
                  if not args.unit or unit_id in set(args.unit)]
        try:
            engine_module("run_regression_ci")   # import once, before the pool
        except Exception:  # noqa: BLE001
            pass
        h3_resolution = episode_h3_resolution(args.episode)
        frame_aspect = episode_frame_aspect(args.episode)
        measured = parallel_map(lambda unit_id: technical_checks(
            unit_id, unit_media(args.episode, unit_id),
            units[unit_id]["expectations"].get("duration_seconds"),
            p.postgen_dir / unit_id, h3_resolution=h3_resolution,
            **({"aspect": frame_aspect} if frame_aspect else {})), wanted)
        out = [{"unit_id": unit_id, **measured[unit_id]} for unit_id in wanted]
        print(json.dumps({"units": [{"unit_id": row["unit_id"], "status": row["status"],
                                     "failures": row["failures"][:6]} for row in out]},
                         ensure_ascii=False, indent=2)[:4000])
        return 0

    summary = run(args.episode, review_path=args.review, units=args.unit or None, remeasure=args.remeasure,
                  language=args.language)
    print(json.dumps({"status": summary["status"], "units": summary["unit_count"],
                      "admitted": summary["admitted_count"],
                      "rejected": summary["rejected_count"],
                      "rerolls": summary["reroll_request_count"],
                      "rerolls_not_executable": [r["unit_id"] for r in summary.get("reroll_not_executable") or []],
                      "out": summary["_written_to"]}, ensure_ascii=False))
    return 0 if summary["status"] == "ADMIT_ALL" else 2


if __name__ == "__main__":
    import nalu_lowmem as _lowmem  # noqa: E402 -- low-memory boxes: one heavy QA process at a time
    with _lowmem.heavy_qa_lock("post_generation_qa_runner", when=_lowmem.subcommand_in(("run", "technical"))):
        raise SystemExit(main())
