#!/usr/bin/env python3
"""Must-check defect list of the final audience review (line owner 2026-11-19, after watching published episodes of
《摄政王她又来找茬了》 on device …0841).

The independent final reviewer is asked SPECIFICALLY, with timestamps, about six defects the owner saw on screen:

  QA-BURNED-TEXT          model-burned text or subtitles inside the picture (a stray big 「能」 under our subtitle)
  QA-DIALOGUE-TAIL-CUT    a line's last syllable cut off at a cut, or no natural pause after a line ends
  QA-OVERSIZED-MASK       an oversized blur / cover box over the picture (S7 text cover gone wrong)
  QA-LOOKALIKE-CAST       two different characters who look alike
  QA-SUBTITLE-WRAP        our subtitle wrapping badly (a lone 「！」 on its own line)
  QA-BGM-DISCONTINUOUS    music that plays for a shot or two and stops, or starts / stops abruptly at a cut
  QA-SKIN-SHEEN-DRIFT     (2026-11-20, KO E01 on device …0080) a face turning oily / glossy / sweaty, hair turning
                          wet, or skin texture turning crunchy and over-sharpened from one shot to the next
  QA-EDIT-FRAGMENT        (2026-11-21, device 1101 E21) a shot under ~1.2 s, a speaking character on screen who says
                          nothing before the cut, a line cut before it finishes, cuts far too fast
  QA-CAMERA-WOBBLE        (2026-11-21, KO E05 on device …0080) on a locked-off shot the whole frame / the set moves
                          with a character's small movements (fake handheld, jelly warp)
  QA-LOCATION-CONSISTENCY (2026-11-30, 1205 E18) one place drawn as different places inside a scene (car / bus)
  QA-PROCESSING-ARTIFACT  (2026-12-04, 焚骨宴 E01 VU-005 on device …0301) a shot that turned waxy / smeared (「油腻」)
                          or on-screen text / subtitles that drift; measured for free (processing_artifact_check:
                          detail of the cut vs the raw H3 clip, caption-band OCR box drift) and, owner rule, REDONE in
                          the final-fix round -- never released as is under the default terms
  QA-STORY-CONTINUITY     (2026-11-30, 1205 E18) who is where / props / time / cause -> effect / knowledge breaks

Where the engine can measure something for free, the reviewer gets the measurement (``measure``): OCR hits from the
S7 burned-text scan / verify, the gap between each line's ASR end and the next cut, the cover-band area per burned
run, the S3 cross-character similarity, the wrapped rows of every caption (from the burned ASS file) and the music
segments of the S7 BGM plan / audio-bed report.  Every input is READ ONLY (the S7 subtitle, mask, trim and BGM code is
owned elsewhere); a missing file just leaves its measurement out.

Authority: ADVISORY.  Nothing here changes the review's validity, verdict or exit code -- the answer block
``qa_defect_checklist`` is optional and parsed leniently, like ``craft_standard``.  Findings are recorded with
timestamps (``<EP>_QA_DEFECT_CHECKLIST.json``), as ``QA_DEFECT|<item id>`` knowledge events, and listed in the S8
checkpoint.  Routing (owner 2026-11-20): confirmed defects go through the S7 final fix round (final_fix_round.py):
tail cut, wrap and BGM are re-cut for free, a unit with burned text is redone once (paid S6), the oversized mask is
recorded; QA-LOOKALIKE-CAST feeds the knowledge base and the next episode's identity design
(character_distinctness).
"""
from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

SCHEMA = "nalu.qa_defect_checklist.v1"
BLOCK_SCHEMA = "nalu.qa_defect_checklist_review.v1"
FAILURE_TYPE = "QA_DEFECT"
AUTHORITY = "OPTIONAL_ADVISORY_NOT_A_GATE: a missing or malformed block never changes the review"
VERDICTS = ("PASS", "DEFECT", "NA")

#: id -> (zh title, reviewer question, S7-fixable, owner of the fix, related craft-standard item)
ITEMS: dict[str, dict[str, Any]] = {
    "QA-BURNED-TEXT": {
        "title_zh": "画面里模型烧进去的文字/字幕（如字幕下方多出一个大字「能」）",
        "question": "Is there any text or subtitle burned into the PICTURE by the video model (not our caption): stray "
                    "glyphs, a second subtitle line, a big single character under or over our caption?  Two stacked "
                    "identical or near-identical subtitle lines are this defect too (the model burned the line and "
                    "ours sits on it), never a caption wrap.  Give each timestamp.  Use measurements.burned_text (OCR hits) as leads, confirm by eye.",
        "s7_fixable": "WHEN_MASKABLE", "fix_owner": "S7", "craft_item": "C-04"},
    "QA-DIALOGUE-TAIL-CUT": {
        "title_zh": "台词尾音被剪断，或句末没有自然停顿就切走",
        "question": "Is any line's last syllable cut off mid-word at a cut, or does a cut land with no natural pause "
                    "after a line ends?  Give each timestamp.  measurements.dialogue_tail lists every line whose ASR "
                    "end is within 0.25 s of the next cut.",
        "s7_fixable": True, "fix_owner": "S7", "craft_item": "C-08"},
    "QA-OVERSIZED-MASK": {
        "title_zh": "遮挡/模糊框过大，盖住画面（S7 文字遮盖出错）",
        "question": "Is any blur or dark cover box larger than the caption area, covering faces, hands or the action "
                    "(the S7 burned-text cover gone wrong)?  Give each timestamp.  measurements.masks lists the "
                    "cover band of every burned-text run with its share of the frame.",
        "s7_fixable": True, "fix_owner": "S7", "craft_item": "C-13"},
    "QA-LOOKALIKE-CAST": {
        "title_zh": "两个不同角色长得几乎一样",
        "question": "Do two DIFFERENT characters look alike (same face: jaw, nose, eyes, smile) so a viewer could "
                    "confuse them?  Name the shots (timestamps) where each appears.  measurements.lookalike_cast is "
                    "the S3 face-embedding similarity of the identity cards (>= 0.38 = not separable).  Also: does a "
                    "person on screen transform into a different character inside one shot (same framing; face, hair "
                    "or outfit morph into another character, often the one speaking)?  Report it with its timestamp "
                    "as an identity swap.  measurements.identity_swap_risk lists units that open on a frame without "
                    "their declared on-screen speaker (S6, free).",
        "s7_fixable": False, "fix_owner": "engine", "craft_item": "C-12"},
    "QA-SUBTITLE-WRAP": {
        "title_zh": "我们的字幕换行不当（如「！」单独成行）",
        "question": "Does any of OUR captions wrap badly: a lone punctuation mark or a single character on its own "
                    "row, a word split across rows, more than two rows?  Give each timestamp.  "
                    "measurements.subtitle_wrap lists the wrapped rows the engine drew.",
        "s7_fixable": True, "fix_owner": "S7", "craft_item": "S-08"},
    "QA-BGM-DISCONTINUOUS": {
        "title_zh": "配乐断续：只响一两个镜头就停，或在切点生硬起停",
        "question": "Does background music play for only one or two shots and then stop, or start / stop abruptly "
                    "at a cut (no fade)?  Give each timestamp.  measurements.bgm lists the measured music segments "
                    "(start, end, duration, fades) and the flagged runs / edges.",
        "s7_fixable": True, "fix_owner": "S7", "craft_item": "C-16"},
    "QA-SKIN-SHEEN-DRIFT": {
        "title_zh": "人物皮肤突然油光/出汗/头发湿、质感过锐（相邻镜头间脸像抹了油）",
        "question": "Does a character's skin look oily, glossy, wet or sweaty (bright specular patches on the forehead, "
                    "nose or cheeks), hair look wet, or skin texture look harsh and over-sharpened -- in ANY shot, "
                    "also when the neighbouring shots look the same (an oily face from the identity card on is still "
                    "this defect; line owner 2026-11-24, KO E01) -- or turn so from one shot to the next, when the "
                    "scene gives no reason (no rain, water, exertion or tears)?  Give each timestamp.  "
                    "measurements.skin_sheen lists units whose specular share / sharpness / contrast drifted from "
                    "the frame they opened on (S6, free).",
        "s7_fixable": False, "fix_owner": "S6", "craft_item": "C-12"},
    "QA-EDIT-FRAGMENT": {
        "title_zh": "剪辑碎片：1-2 秒的碎镜头、说话的角色一句没说就切走、台词没说完就切、切得太快",
        "question": "Is there any shot shorter than about 1.2 s, a shot of a speaking character who says nothing "
                    "before it cuts away (a 1-2 s silent fragment), a line cut before it finishes, or a stretch "
                    "where the cuts come far too fast to follow?  Give each timestamp.  measurements.s7_edit lists "
                    "the measured fragments, speaker-not-speaking shots, lines ending < 0.15 s before a cut and "
                    "cuts inside a line (free; s7_cut true = a cut the S7 editor made).",
        "s7_fixable": True, "fix_owner": "S7", "craft_item": "C-08"},
    # 2026-11-21 (KO E05 on device ...0080): "the camera shakes along with a character's small movements -- the
    # person AND the background move together"
    "QA-CAMERA-WOBBLE": {
        "title_zh": "固定机位镜头里背景/整个画面跟着人物的小动作一起晃（假手持、果冻变形）",
        "question": "In a shot whose camera should be still, does the WHOLE frame -- walls, door frames, furniture, the "
                    "set behind the people -- move, sway, bob or warp together with a character's small movement (a "
                    "nod, a gesture, a half step), or does the picture wobble like jelly (straight lines bending)?  "
                    "Watch a fixed line of the set against the frame edge.  A smooth, one-direction authored move is "
                    "not this defect.  Give each timestamp.  measurements.camera_wobble lists units whose landed "
                    "take moved the set with the actor (S6, free; people masked out).",
        "s7_fixable": False, "fix_owner": "S6", "craft_item": "C-12"},
    # 2026-11-24 (KO E01 0:39, device ...1437): a man in an office talks and points at the camera with no sound -- S7
    # had muted the voice H3 generated in a unit with no line, the lips kept moving
    "QA-SILENT-MOUTH": {
        "title_zh": "嘴在动却没有声音（像在说话，听不到台词）",
        "question": "Does anyone on screen move their lips as if talking (or murmuring) while no line of theirs is "
                    "heard?  Open-mouthed surprise, breathing or a clenched jaw is not this defect.  Give each "
                    "timestamp and who.  measurements.silent_mouth lists the windows where S7 muted a voice the video "
                    "model generated in a unit with no scripted line (free): look at the mouths there first.",
        "s7_fixable": False, "fix_owner": "S6", "craft_item": "C-08"},
    # 1205 E17 2026-11-29 (engine 17c0377): H3 read the prompt's performance prose aloud around the line
    # ("Underneath we are sorry", "Choice becomes the gift") and dropped a line's second sentence
    "QA-EXTRA-SPEECH": {
        "title_zh": "多念了剧本外的词（模型把提示词念出来）或漏了一整句台词",
        "question": "Does anyone SAY words that are not in the planned line -- an extra phrase before, inside or after "
                    "it (often stage-direction words such as \"underneath\", \"holds back\", a goal or a feeling "
                    "read aloud) -- or is a whole planned sentence of a line missing?  Give each timestamp and the "
                    "words.  measurements.extra_speech lists, per unit, the content words the final-cut ASR heard "
                    "beyond the planned line and the planned sentences it did not hear (free).",
        "s7_fixable": False, "fix_owner": "S6", "craft_item": "C-08"},
    # 2026-11-30 (1205 E18, line owner: "男女主一会儿在车里，一会在公交车里"): one place drawn as a car, a minivan and a
    # city bus inside one scene; the family that should stand outside the car window sat inside the bus with her
    "QA-LOCATION-CONSISTENCY": {
        "title_zh": "地点不一致：同一场里同一个地点画成了不同的地方（一会轿车一会公交车、车内变车外）",
        "question": "Inside one scene, is the same place drawn as different places -- a car in one shot and a van or "
                    "a bus in the next, different seat rows / layout, inside vs outside, a room whose architecture "
                    "or furniture changes -- or is a place not the one the plan names?  Give each timestamp and what "
                    "it shows vs the scene's other shots.  measurements.storyboard_review lists what the pre-video "
                    "storyboard review (S5, on the keyframes) found and could not repair.",
        "s7_fixable": False, "fix_owner": "S1/S5", "craft_item": "C-06"},
    # 2026-12-04 (焚骨宴 E01 VU-005, device …0301): the S7 lock-off warp smeared the 「你们自己掂量」 shot and moved
    # the caption H3 had burned into it.  Owner rule: such a unit is REDONE (its one redo / a re-render without the
    # processing) in the final-fix round, never released as is under the default terms
    "QA-PROCESSING-ARTIFACT": {
        "title_zh": "画面「油腻」（蜡感、涂抹、过度平滑）或字幕/画面文字在屏幕上漂移晃动",
        "question": "Does any shot look waxy, smeared or over-smoothed (「油腻」: skin and cloth like plastic, fine "
                    "texture gone) compared with the shots around it, or does any subtitle or on-screen text drift, "
                    "slide, wobble or change size while it is shown (a subtitle must stay pixel-still)?  Give each "
                    "timestamp.  measurements.processing_detail lists units whose fine detail fell against the raw "
                    "video-model clip (relative < 0.85 = smeared by our processing); "
                    "measurements.av_evidence_pack.subtitle_drift_runs lists caption-band lines whose box moved.",
        "s7_fixable": True, "fix_owner": "S7/S6", "craft_item": "C-12"},
    "QA-STORY-CONTINUITY": {
        "title_zh": "故事不连贯：谁在哪、道具、时间、因果、谁知道什么前后对不上",
        "question": "Does the story stay continuous between consecutive shots and scenes: who is where (inside / "
                    "outside, someone who left appearing again), who holds which prop, the time of day, cause -> "
                    "effect from one scene to the next, a character acting on something they cannot know?  Give "
                    "both timestamps of each break.  measurements.storyboard_review lists the continuity breaks the "
                    "pre-video storyboard review found on the keyframes.",
        "s7_fixable": False, "fix_owner": "S1", "craft_item": "C-09"},
}
ITEM_IDS = tuple(ITEMS)

# measurement thresholds (advisory flags handed to the reviewer, never verdicts)
TAIL_CLIPPED_S = 0.08        # line end within 80 ms of the cut (or past it): the last syllable is likely clipped
TAIL_NO_PAUSE_S = 0.25       # < 250 ms between the line's end and the cut: no natural pause
#: the caption band of the burned-text cover policy is 0.88 x 0.15 = 0.13 of the frame; a cover over 20 % of the
#: frame or taller than 20 % of its height is larger than any caption needs
OVERSIZED_MASK_AREA = 0.20
OVERSIZED_MASK_HEIGHT = 0.20
BGM_SHORT_RUN_S = 8.0        # a music run shorter than ~2 shots
BGM_ABRUPT_FADE_S = 0.30     # an edge with less fade than this ...
BGM_EDGE_AT_CUT_S = 0.15     # ... within this of a cut is "abrupt at a cut"
BGM_MERGE_GAP_S = 0.30       # segments closer than this are one continuous run
LONE_ROW_RE = re.compile(r"^[\s，。！？；：、,.!?;:…—\-「」『』“”\"'()（）]*$")


def _num(value: Any) -> float | None:
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return number if number == number else None


def _read(path: Any) -> Any:
    try:
        return json.loads(Path(str(path)).read_text(encoding="utf-8"))
    except (OSError, ValueError, TypeError):
        return None


def _cuts(shots: list[dict[str, Any]]) -> list[float]:
    return sorted({round(float(s["end_seconds"]), 3) for s in shots or [] if _num(s.get("end_seconds")) is not None})


# --------------------------------------------------------------------------- measurements
def measure_burned_text(scan: Any, verify: Any) -> dict[str, Any]:
    """OCR hits per timestamp from the S7 burned-text scan (runs it covered) and verify (text still readable)."""
    out: dict[str, Any] = {"source": "S7 burned_text_cover scan/verify (read only)"}
    if isinstance(verify, dict):
        rows = []
        for key, kind in (("text_outside_bar", "OUTSIDE_CAPTION_BAR"),
                          ("text_inside_bar_not_the_caption", "INSIDE_BAR_NOT_OUR_CAPTION")):
            for row in verify.get(key) or []:
                if isinstance(row, dict):
                    rows.append({"t": row.get("t"), "kind": kind, "chars": len(str(row.get("text") or "")),
                                 "text": str(row.get("text") or "")[:12], "box": row.get("box")})
        out["verify_status"] = verify.get("status")
        out["hits"] = sorted(rows, key=lambda r: _num(r.get("t")) or 0.0)[:40]
    if isinstance(scan, dict):
        out["covered_runs"] = [[_num(a), _num(b)] for a, b in (scan.get("intervals") or [])][:40]
        out["covered_seconds"] = scan.get("seconds")
    return out if len(out) > 1 else {}


def measure_masks(scan: Any) -> dict[str, Any]:
    """Cover band per burned-text run (as a share of the frame) -- the S7 mask report, read only."""
    if not isinstance(scan, dict):
        return {}
    intervals, bands = scan.get("intervals") or [], scan.get("bands") or []
    rows = []
    for (start, end), band in zip(intervals, bands):
        if not isinstance(band, dict):
            continue
        w = max(0.0, float(band.get("x1", 0)) - float(band.get("x0", 0)))
        h = max(0.0, float(band.get("y1", 0)) - float(band.get("y0", 0)))
        area = round(w * h, 4)
        rows.append({"start": _num(start), "end": _num(end), "band": band, "area_frac": area,
                     "height_frac": round(h, 4),
                     "oversized": area > OVERSIZED_MASK_AREA or h > OVERSIZED_MASK_HEIGHT})
    return {"source": "S7 burned_text_cover scan bands (read only)", "runs": rows[:40],
            "oversized": [r for r in rows if r["oversized"]][:20],
            "thresholds": {"area_frac": OVERSIZED_MASK_AREA, "height_frac": OVERSIZED_MASK_HEIGHT}}


def measure_dialogue_tail(asr: Any, shots: list[dict[str, Any]]) -> dict[str, Any]:
    """For every final-cut ASR line window: the gap between its end and the next cut of the decoded final MP4."""
    rows_in = asr if isinstance(asr, list) else ((asr or {}).get("segments") or (asr or {}).get("windows") or []
                                                 if isinstance(asr, dict) else [])
    cuts = _cuts(shots)
    if not rows_in or not cuts:
        return {}
    rows = []
    for row in rows_in:
        if not isinstance(row, dict) or str(row.get("presence") or "") == "VOICE_OVER":
            continue
        start, end = _num(row.get("start")), _num(row.get("end"))
        if start is None or end is None:
            continue
        nxt = next((c for c in cuts if c >= end - 0.02), None)
        if nxt is None:
            continue
        gap = round(nxt - end, 3)
        flag = "LIKELY_CLIPPED" if gap < TAIL_CLIPPED_S else "NO_PAUSE" if gap < TAIL_NO_PAUSE_S else None
        rows.append({"line_start": round(start, 3), "line_end": round(end, 3), "next_cut": nxt,
                     "gap_seconds": gap, "unit_id": row.get("unit_id"), **({"flag": flag} if flag else {})})
    flagged = [r for r in rows if r.get("flag")]
    return {"source": "final-cut ASR windows vs measured shot cuts", "lines": len(rows), "flagged": flagged[:40],
            "thresholds": {"likely_clipped_s": TAIL_CLIPPED_S, "no_pause_s": TAIL_NO_PAUSE_S}}


_ASS_TIME = re.compile(r"(\d+):(\d{2}):(\d{2}(?:\.\d+)?)")


def _ass_seconds(value: str) -> float | None:
    m = _ASS_TIME.fullmatch(value.strip())
    return int(m.group(1)) * 3600 + int(m.group(2)) * 60 + float(m.group(3)) if m else None


def measure_subtitle_wrap(ass_text: str | None) -> dict[str, Any]:
    """The wrapped rows of every caption the engine drew (``\\N`` in the burned ASS file): a lone punctuation row,
    a one-character row or more than two rows are flagged."""
    if not ass_text:
        return {}
    rows, flagged = 0, []
    for line in ass_text.splitlines():
        if not line.startswith("Dialogue:"):
            continue
        parts = line.split(",", 9)
        if len(parts) < 10:
            continue
        start, end = _ass_seconds(parts[1]), _ass_seconds(parts[2])
        text = re.sub(r"\{[^}]*\}", "", parts[9])
        wrapped = [r for r in text.split("\\N")]
        rows += 1
        reasons = []
        if len(wrapped) > 1 and any(LONE_ROW_RE.match(r) for r in wrapped):
            reasons.append("LONE_PUNCTUATION_ROW")
        if len(wrapped) > 1 and any(len(r.strip()) == 1 and not LONE_ROW_RE.match(r) for r in wrapped):
            reasons.append("ONE_CHARACTER_ROW")
        if len(wrapped) > 2:
            reasons.append("MORE_THAN_TWO_ROWS")
        if reasons:
            flagged.append({"start": start, "end": end, "rows": wrapped, "reasons": reasons})
    return {"source": "burned subtitle ASS (read only)", "captions": rows, "flagged": flagged[:40]}


def measure_bgm(plan: Any, bed: Any, shots: list[dict[str, Any]]) -> dict[str, Any]:
    """Music segments of the S7 BGM plan (paid cues) and the audio-bed report (pad regions), read only: each with
    start, end, duration and fades; contiguous segments merged into runs; runs shorter than BGM_SHORT_RUN_S and
    run edges with < BGM_ABRUPT_FADE_S of fade landing within BGM_EDGE_AT_CUT_S of a cut are flagged."""
    segments = []
    for cue in ((plan or {}).get("cues") or []) if isinstance(plan, dict) else []:
        start, dur = _num(cue.get("timeline_start")), _num(cue.get("duration"))
        if start is None or dur is None or dur <= 0:
            continue
        segments.append({"kind": "CUE", "id": cue.get("cue_id"), "start": round(start, 3),
                         "end": round(start + dur, 3), "duration": round(dur, 3),
                         "fade_in_s": _num(cue.get("fade_in_s")), "fade_out_s": _num(cue.get("fade_out_s"))})
    if isinstance(bed, dict):
        pad_fade = _num(((bed.get("params") or {}).get("pad_edge_fade_s")))
        for region in bed.get("pad_regions") or []:
            start, end = _num(region.get("start")), _num(region.get("end"))
            if start is None or end is None or end <= start:
                continue
            segments.append({"kind": "PAD", "id": region.get("before_cue") or region.get("after_cue"),
                             "start": round(start, 3), "end": round(end, 3), "duration": round(end - start, 3),
                             "fade_in_s": pad_fade, "fade_out_s": pad_fade})
        mode = (bed.get("params") or {}).get("music_mode")
    else:
        mode = None
    if not segments:
        return {}
    segments.sort(key=lambda s: s["start"])
    runs: list[dict[str, Any]] = []
    for seg in segments:
        if runs and seg["start"] - runs[-1]["end"] <= BGM_MERGE_GAP_S:
            runs[-1]["end"] = max(runs[-1]["end"], seg["end"])
            runs[-1]["fade_out_s"] = seg["fade_out_s"]
            runs[-1]["segments"] += 1
        else:
            runs.append({"start": seg["start"], "end": seg["end"], "fade_in_s": seg["fade_in_s"],
                         "fade_out_s": seg["fade_out_s"], "segments": 1})
    cuts = _cuts(shots)
    duration_end = max((float(s.get("end_seconds") or 0) for s in shots or []), default=None)
    flagged = []
    for run in runs:
        run["duration"] = round(run["end"] - run["start"], 3)
        reasons = []
        if run["duration"] < BGM_SHORT_RUN_S:
            reasons.append("SHORT_RUN")
        for edge, fade_key, label in ((run["start"], "fade_in_s", "ABRUPT_START_AT_CUT"),
                                      (run["end"], "fade_out_s", "ABRUPT_STOP_AT_CUT")):
            fade = run.get(fade_key)
            at_cut = any(abs(edge - c) <= BGM_EDGE_AT_CUT_S for c in cuts)
            at_film_edge = edge <= 0.05 or (duration_end is not None and edge >= duration_end - 0.05)
            if at_cut and not at_film_edge and (fade is None or fade < BGM_ABRUPT_FADE_S):
                reasons.append(label)
        if reasons:
            flagged.append({**run, "reasons": reasons})
    return {"source": "S7 BGM plan cues + audio-bed pad regions (read only)", "music_mode": mode,
            "segments": segments[:40], "runs": runs[:40], "flagged": flagged[:20],
            "thresholds": {"short_run_s": BGM_SHORT_RUN_S, "abrupt_fade_s": BGM_ABRUPT_FADE_S,
                           "edge_at_cut_s": BGM_EDGE_AT_CUT_S}}


def measure_lookalike(report: Any) -> dict[str, Any]:
    """The S3 cross-character similarity (character_distinctness report)."""
    if not isinstance(report, dict) or not report:
        return {}
    pairs = [{k: r.get(k) for k in ("a", "b", "cosine")} for r in (report.get("pairs") or [])[:12]]
    out = {"source": "S3 identity cards, InsightFace cosine between different characters",
           "method": report.get("method"), "threshold": report.get("threshold"), "status": report.get("status"),
           "pairs": pairs, "too_similar": [{k: r.get(k) for k in ("a", "b", "cosine")}
                                           for r in report.get("too_similar") or []],
           "advisories": report.get("advisories") or []}
    if report.get("method") and "ANIME" in str(report.get("method")):
        out["answers"] = report.get("answers") or []
    return out


def measure_s6_burn_unresolved(state: Any) -> dict[str, Any]:
    """Units whose S6 burned-text retries (h3_burn_retry, line owner 2026-11-19) did not clear the burn: the kept
    take still carries model-burned text.  Read only from the S6 wave state ``s6_burn_retry``; {} when none."""
    rows = []
    for uid, rec in sorted(((state or {}).get("s6_burn_retry") or {}).items()):
        if not isinstance(rec, dict) or not rec.get("burned_text_unresolved"):
            continue
        band = rec.get("residual_text_band") if isinstance(rec.get("residual_text_band"), dict) else None
        rows.append({"unit_id": uid, "reason": rec.get("unresolved_reason"),
                     "retries": len(rec.get("attempts") or []),
                     "kept_take_burned_frames": rec.get("kept_take_burned_frames"),
                     "kept_take_sha256": rec.get("kept_take_sha256"),
                     # 2026-11-21 (JA-01 E04): the kept take still shows the identity sheet / its burned text sits in
                     # our subtitle band -- the final fix round takes the unit (final_fix_round.s6_unresolved_findings)
                     **({"sheet_leak": True} if rec.get("kept_take_sheet_leak") else {}),
                     **({"residual_in_subtitle_band": True, "residual_text_band": band} if band else {})})
    return {"source": "S6 wave state s6_burn_retry (read only)", "units": rows} if rows else {}


def measure_camera_wobble(state: Any, stabilize: Any = None) -> dict[str, Any]:
    """Units whose S6 take of a locked-off unit moved the SET with the actor (tools/h3_camera_wobble, 2026-11-21):
    every measured wobble (``s6_burn_retry`` checks), and the units whose KEPT take still wobbles
    (``camera_wobble_unresolved``) with whether S7 stabilised it (``<EP>_CLIP_STABILIZE.json`` applied a LOCK_OFF /
    SMOOTH output).  Read only; {} when none."""
    stabilised = set()
    for row in ((stabilize or {}).get("results") or []) if isinstance(stabilize, dict) else []:
        if isinstance(row, dict) and row.get("mode") in ("LOCK_OFF", "SMOOTH"):
            stabilised.add(Path(str(row.get("source") or "")).stem)
    measured, unresolved = [], []
    for uid, rec in sorted(((state or {}).get("s6_burn_retry") or {}).items()):
        if not isinstance(rec, dict):
            continue
        for sha, check in (rec.get("checks") or {}).items():
            wob = (check or {}).get("camera_wobble") if isinstance(check, dict) else None
            if isinstance(wob, dict) and wob.get("status") == "WOBBLE":
                measured.append({"unit_id": uid, "take_sha256": sha, **{k: wob.get(k) for k in (
                    "severity", "reasons", "excursion_pct", "coupling", "reversals_per_s") if wob.get(k) is not None}})
        if rec.get("camera_wobble_unresolved"):
            kept = rec.get("kept_take_wobble") if isinstance(rec.get("kept_take_wobble"), dict) else {}
            unresolved.append({"unit_id": uid, "camera_wobble": True, "reason": rec.get("unresolved_reason"),
                               "retries": len(rec.get("attempts") or []), "severity": kept.get("severity"),
                               "excursion_pct": kept.get("excursion_pct"),
                               "s7_stabilized": uid in stabilised,
                               **({"burned_text": True} if rec.get("burned_text_unresolved") else {})})
    if not measured and not unresolved:
        return {}
    return {"source": "S6 wave state s6_burn_retry camera_wobble + S7 CLIP_STABILIZE (read only)",
            "measured": measured[:40], "unresolved": unresolved[:40]}


def measure_skin_sheen(tails_dir: Any) -> dict[str, Any]:
    """Units whose landed clip drifted toward an oily / glossy / over-sharpened face (S6 ``<unit>.skin_sheen.json``
    beside the real final frames, tools/tail_frame_normalize.sheen_drift).  Only the take currently on the assembly
    path counts (its ``source_sha256`` must match the tail's ``.source.sha256`` marker).  {} when none."""
    if not tails_dir or not Path(str(tails_dir)).is_dir():
        return {}
    rows = []
    for path in sorted(Path(str(tails_dir)).glob("*.skin_sheen.json")):
        row = _read(path)
        if not isinstance(row, dict) or not row.get("flagged"):
            continue
        uid = str(row.get("unit_id") or path.name.split(".skin_sheen.json")[0])
        marker = path.with_name(f"{uid}.source.sha256")
        try:
            current = marker.read_text(encoding="utf-8").strip()
        except OSError:
            current = ""
        if current and row.get("source_sha256") and current != row.get("source_sha256"):
            continue  # a superseded take
        rows.append({"unit_id": uid, "reasons": row.get("reasons") or [],
                     "worst": {name: (c or {}).get("worst") for name, c in (row.get("comparisons") or {}).items()}})
    return {"source": "S6 skin-sheen drift per landed unit (read only)", "units": rows[:40],
            "thresholds": (_read(Path(str(tails_dir)) / f"{rows[0]['unit_id']}.skin_sheen.json") or {}).get(
                "thresholds") if rows else None} if rows else {}


def measure_silent_mouth(report: Any) -> dict[str, Any]:
    """Units where S7 muted a voice the video model generated although the unit has no scripted line
    (``<EP>_SILENT_UNIT_STRAY_SPEECH.json``, tools/silent_unit_stray_speech.plan): the picture may show lips moving in
    silence.  One row per flagged unit with its timeline window (first to last muted second).  {} when none."""
    if not isinstance(report, dict):
        return {}
    flagged = {str(r.get("unit_id")): r for r in report.get("units") or []
               if isinstance(r, dict) and r.get("muted") and r.get("flagged")}
    spans: dict[str, list[float]] = {}
    for w in report.get("mute_windows") or []:
        uid = str((w or {}).get("unit_id"))
        a, b = _num((w or {}).get("start_seconds")), _num((w or {}).get("end_seconds"))
        if uid not in flagged or a is None or b is None:
            continue
        cur = spans.setdefault(uid, [a, b])
        cur[0], cur[1] = min(cur[0], a), max(cur[1], b)
    rows = [{"unit_id": uid, "window": [round(a, 2), round(b, 2)],
             "speech_seconds": flagged[uid].get("speech_seconds")} for uid, (a, b) in spans.items()]
    rows.sort(key=lambda r: r["window"][0])
    return {"source": "S7 stray-speech mute report (read only)", "units": rows[:40]} if rows else {}


def _gate():
    try:
        from tools import source_video_dialogue_gate as gate  # noqa: PLC0415
    except ModuleNotFoundError:  # pragma: no cover - flat tools/ on sys.path
        import source_video_dialogue_gate as gate  # type: ignore  # noqa: PLC0415
    return gate


def measure_extra_speech(asr: Any, contract: Any, grouping: Any = None) -> dict[str, Any]:
    """Per unit of the final cut: the content words the ASR heard beyond the planned line(s) and the planned
    sentences it did not hear (source_video_dialogue_gate.speech_precision; 1205 E17 2026-11-29).  ``asr`` = the
    final-cut ASR windows (unit_id, shot_id, text); ``contract`` = the generation contract (shots[].dialogue);
    ``grouping`` = the unit grouping plan (unit -> editorial_shot_ids; else the windows' own shot ids).  Only
    units with both a planned line and heard text are measured.  {} when nothing is flagged."""
    rows_in = asr if isinstance(asr, list) else ((asr or {}).get("segments") or (asr or {}).get("windows") or []
                                                 if isinstance(asr, dict) else [])
    if not rows_in or not isinstance(contract, dict):
        return {}
    language = str(contract.get("dialogue_language") or "zh").lower()[:2]
    lines = {}
    for shot in contract.get("shots") or []:
        raw = str(shot.get("dialogue") or (shot.get("prompt_spec") or {}).get("dialogue") or "")
        spoken = [r.split("：", 1)[-1] if "：" in r[:40] else (r.split(":", 1)[-1] if language != "zh" and ":" in r[:40]
                                                              else r) for r in raw.splitlines() if r.strip()]
        if spoken:
            lines[str(shot.get("shot_id"))] = (" " if language in ("en", "ko", "es") else "").join(s.strip() for s in spoken)
    unit_shots = {str(u.get("unit_id")): [str(x) for x in u.get("editorial_shot_ids") or []]
                  for u in ((grouping or {}).get("units") or []) if isinstance(u, dict)}
    heard: dict[str, list[dict[str, Any]]] = {}
    for row in rows_in:
        if isinstance(row, dict) and row.get("unit_id") and row.get("text") and str(row.get("presence") or "") != "VOICE_OVER":
            heard.setdefault(str(row["unit_id"]), []).append(row)
    gate = _gate()
    joiner = " " if language in ("en", "ko", "es") else ""
    flagged = []
    for uid, rows in heard.items():
        shots = unit_shots.get(uid) or list(dict.fromkeys(str(r.get("shot_id")) for r in rows if r.get("shot_id")))
        planned = joiner.join(lines[s] for s in shots if s in lines)
        if not planned:
            continue
        text = " ".join(str(r["text"]).strip() for r in rows)
        verdict = gate.speech_precision(planned, text, language)
        if verdict["verdict"] == "CLEAN":
            continue
        starts = [_num(r.get("start")) for r in rows if _num(r.get("start")) is not None]
        ends = [_num(r.get("end")) for r in rows if _num(r.get("end")) is not None]
        flagged.append({"unit_id": uid, "verdict": verdict["verdict"], "extra": verdict.get("extra") or [],
                        "missing_sentences": verdict.get("missing_sentences") or [],
                        **({"window": [round(min(starts), 2), round(max(ends), 2)]} if starts and ends else {}),
                        "planned": planned[:200], "heard": text[:200]})
    flagged.sort(key=lambda r: (r.get("window") or [0])[0])
    return {"source": "final-cut ASR windows vs the contract's planned lines (precision + sentence recall)",
            "language": language, "units": flagged[:40]} if flagged else {}


def measure_identity_swap_risk(keyframes_dir: Any) -> dict[str, Any]:
    """Tail-started units whose start frame (the predecessor's real tail) does not show the storyboard's on-screen
    speaker / cast (``identity_swap_risk`` on ``keyframes/<shot>-keyframe-v1.derived.json``, written by S6
    materialise_derived_keyframes from the declared cast; JA-01 anime E01 2026-11-20).  {} when none."""
    if not keyframes_dir or not Path(str(keyframes_dir)).is_dir():
        return {}
    rows = []
    for path in sorted(Path(str(keyframes_dir)).glob("*.derived.json")):
        row = _read(path)
        risk = row.get("identity_swap_risk") if isinstance(row, dict) else None
        if isinstance(risk, dict) and risk.get("reasons"):
            rows.append({"unit_id": row.get("unit_id"), "shot_id": row.get("shot_id"), "reasons": risk["reasons"],
                         "tail_cast": risk.get("tail_cast"), "first_shot_cast": risk.get("first_shot_cast")})
    return {"source": "S6 declared-cast start-frame check (read only)", "units": rows[:40]} if rows else {}


def measure_s7_edit(asr: Any, shots: list[dict[str, Any]], timeline: Any = None, performance_cut: Any = None,
                    recut: Any = None) -> dict[str, Any]:
    """The S7 edit invariants measured on the delivered cut (tools/s7_edit_invariants.measure_cut): fragments under
    the minimum shot, speaking-unit shots without their line, lines ending < 0.15 s before a cut, cuts inside a line.
    ``timeline`` the release timeline (unit windows; its boundaries are S7's own cuts), ``performance_cut`` the S7
    performance-cut report (which units are SPEAKING), ``recut`` the unit re-cut report (internal cuts)."""
    try:
        from tools import s7_edit_invariants as inv  # noqa: PLC0415
    except ImportError:
        import s7_edit_invariants as inv  # type: ignore  # noqa: PLC0415
    lines = asr if isinstance(asr, list) else ((asr or {}).get("segments") or (asr or {}).get("windows") or []
                                               if isinstance(asr, dict) else [])
    if not shots:
        return {}
    timeline = timeline if isinstance(timeline, dict) else {}
    segments = [r for r in timeline.get("segments") or [] if isinstance(r, dict)]
    cuts = [float(r["output_end"]) for r in segments[:-1] if _num(r.get("output_end")) is not None]
    recut_units = ((recut or {}).get("units") or {}) if isinstance(recut, dict) else {}
    for r in segments:
        row = recut_units.get(str(r.get("unit_id"))) or {}
        if row.get("status") == "APPLIED" and _num(r.get("output_start")) is not None:
            cuts += [float(r["output_start"]) + float(c) for c in row.get("internal_cuts_s") or []
                     if _num(c) is not None]
    perf_rows = ((performance_cut or {}).get("units") or []) if isinstance(performance_cut, dict) else []
    if perf_rows:
        speaking = {str(r.get("unit_id")) for r in perf_rows if r.get("kind") == "SPEAKING"}
    else:   # no performance cut: a unit whose own lines are heard in the final cut is a speaking unit
        speaking = {str(r.get("unit_id")) for r in lines if isinstance(r, dict) and r.get("unit_id")
                    and str(r.get("presence") or "") != "VOICE_OVER"}
    content = _num(timeline.get("content_runtime_seconds"))
    exclude = [(content, float("inf"))] if content else []
    out = inv.measure_cut(shots=shots, lines=lines, unit_windows=segments, speaking_units=speaking, s7_cuts=cuts,
                          exclude=exclude)
    return out if any(out["counts"].values()) or out.get("pacing") else {}


def measure_storyboard_review(record: Any) -> dict[str, Any]:
    """PRE_VIDEO_STORYBOARD_REVIEW_V1 (storyboard_review.py, S5): what the keyframe review found and did not repair,
    keyed by shot (the cut's units carry the same shots).  {} when the episode had no review."""
    if not isinstance(record, dict) or not record.get("status"):
        return {}
    rows = []
    for row in record.get("remaining") or []:
        if not isinstance(row, dict):
            continue
        classes = [str(c) for c in row.get("classes") or []]
        item = "QA-STORY-CONTINUITY" if any(c in ("STORY_CONTINUITY", "TEXT_AMBIGUOUS") for c in classes) \
            else "QA-LOCATION-CONSISTENCY"
        rows.append({"item_id": item, "shots": [row["shot_id"]] if row.get("shot_id") else list(row.get("shots") or []),
                     "classes": classes, "severity": row.get("severity"), "seen": _clean(row.get("seen"), 160)})
    repaired = [r.get("shot_id") for r in record.get("repairs") or [] if r.get("outcome") == "REPAIRED"]
    return {"status": record.get("status"), "remaining": rows[:30], "repaired_shots": repaired} \
        if rows or repaired else {"status": record.get("status"), "remaining": []}


def measure(*, shots: list[dict[str, Any]], asr: Any = None, scan_path: Any = None, verify_path: Any = None,
            ass_path: Any = None, distinctness_path: Any = None, bgm_plan_path: Any = None,
            audio_bed_path: Any = None, s6_wave_state_path: Any = None,
            skin_sheen_dir: Any = None, keyframes_dir: Any = None, release_timeline_path: Any = None,
            performance_cut_path: Any = None, unit_recut_path: Any = None,
            stabilize_summary_path: Any = None, silent_speech_path: Any = None,
            contract_path: Any = None, grouping_path: Any = None,
            storyboard_review_path: Any = None, final_video_path: Any = None,
            agentcut_project_path: Any = None, video_dir: Any = None) -> dict[str, Any]:
    """All free measurements, each best-effort ({} when its input is missing).  Never raises."""
    out: dict[str, Any] = {}
    steps = (
        ("burned_text", lambda: measure_burned_text(_read(scan_path), _read(verify_path))),
        ("masks", lambda: measure_masks(_read(scan_path))),
        ("dialogue_tail", lambda: measure_dialogue_tail(asr, shots)),
        ("subtitle_wrap", lambda: measure_subtitle_wrap(
            Path(str(ass_path)).read_text(encoding="utf-8") if ass_path and Path(str(ass_path)).is_file() else None)),
        ("lookalike_cast", lambda: measure_lookalike(_read(distinctness_path))),
        ("bgm", lambda: measure_bgm(_read(bgm_plan_path), _read(audio_bed_path), shots)),
        ("s6_burn_unresolved", lambda: measure_s6_burn_unresolved(_read(s6_wave_state_path))),
        ("skin_sheen", lambda: measure_skin_sheen(skin_sheen_dir)),
        ("identity_swap_risk", lambda: measure_identity_swap_risk(keyframes_dir)),
        ("s7_edit", lambda: measure_s7_edit(asr, shots, _read(release_timeline_path), _read(performance_cut_path),
                                            _read(unit_recut_path))),
        ("camera_wobble", lambda: measure_camera_wobble(_read(s6_wave_state_path), _read(stabilize_summary_path))),
        ("silent_mouth", lambda: measure_silent_mouth(_read(silent_speech_path))),
        ("extra_speech", lambda: measure_extra_speech(asr, _read(contract_path), _read(grouping_path))),
        ("storyboard_review", lambda: measure_storyboard_review(_read(storyboard_review_path))),
        ("processing_detail", lambda: measure_processing_detail(final_video_path, _read(agentcut_project_path),
                                                                video_dir)),
    )
    for key, fn in steps:
        try:
            value = fn()
        except Exception as exc:  # noqa: BLE001 -- advisory measurement
            value = {"error": f"{type(exc).__name__}:{str(exc)[:120]}"}
        if value:
            out[key] = value
    return out


#: measurement key -> item id
MEASUREMENT_ITEM = {"burned_text": "QA-BURNED-TEXT", "masks": "QA-OVERSIZED-MASK",
                    "dialogue_tail": "QA-DIALOGUE-TAIL-CUT", "subtitle_wrap": "QA-SUBTITLE-WRAP",
                    "lookalike_cast": "QA-LOOKALIKE-CAST", "bgm": "QA-BGM-DISCONTINUOUS",
                    "s6_burn_unresolved": "QA-BURNED-TEXT", "skin_sheen": "QA-SKIN-SHEEN-DRIFT",
                    "identity_swap_risk": "QA-LOOKALIKE-CAST", "s7_edit": "QA-EDIT-FRAGMENT",
                    "camera_wobble": "QA-CAMERA-WOBBLE", "silent_mouth": "QA-SILENT-MOUTH",
                    "extra_speech": "QA-EXTRA-SPEECH", "storyboard_review": "QA-LOCATION-CONSISTENCY",
                    "processing_detail": "QA-PROCESSING-ARTIFACT"}


def measure_processing_detail(final_video: Any, project: Any, video_dir: Any) -> dict[str, Any]:
    """Fine detail of the cut vs the raw H3 clip per unit (processing_artifact_check.measure_detail): a unit our
    per-clip motion processing re-rendered that lost detail against the untouched units is OILY.  {} without inputs."""
    if not final_video or not isinstance(project, dict) or not video_dir or not Path(str(final_video)).is_file():
        return {}
    import processing_artifact_check as _pac  # noqa: PLC0415 -- same directory
    out = _pac.measure_detail(Path(str(final_video)), project, Path(str(video_dir)))
    return out if out.get("status") == "MEASURED" else {}


def processing_artifact_rows(measurements: dict[str, Any] | None) -> list[dict[str, Any]]:
    """OILY units + SUBTITLE_DRIFT runs (the A/V pack's caption-band OCR) joined per unit -- the final-fix round's
    PROCESSING_ARTIFACT findings (owner rule 2026-12-04: redone, never released as is)."""
    import processing_artifact_check as _pac  # noqa: PLC0415
    m = measurements or {}
    return _pac.rows(m.get("processing_detail") or {},
                     ((m.get("av_evidence_pack") or {}).get("subtitle_drift_runs") or []))


def reviewer_request(measurements: dict[str, Any]) -> dict[str, Any]:
    """The ``qa_defect_checklist_request`` block of the final-audience request."""
    return {
        "authority": AUTHORITY,
        "instruction": (
            "MUST-CHECK (line owner 2026-11-19): in the same viewing passes, check each item below SPECIFICALLY and "
            "fill the optional answer block qa_defect_checklist: items {item id: {verdict PASS|DEFECT|NA, findings "
            "[{at_seconds or window [a, b], note}]}}.  Every DEFECT needs at least one timestamp.  The numbers in "
            "measurements were measured on this cut for free: use them as leads and confirm or reject them by eye / "
            "ear; a measured flag you could not see or hear is PASS with a note.  Also list a confirmed defect in "
            "problems with its severity (P0-P3) as usual."),
        "items": [{"id": iid, "title_zh": row["title_zh"], "question": row["question"],
                   "s7_fixable": row["s7_fixable"], "craft_item": row["craft_item"]} for iid, row in ITEMS.items()],
        "measurements": measurements,
        "answer_block": {"items": {iid: {"verdict": "PASS|DEFECT|NA",
                                         "findings": [{"at_seconds": 0.0, "note": "what, where"}]}
                                   for iid in ITEM_IDS}},
    }


# --------------------------------------------------------------------------- lenient parse + findings
def _clean(value: Any, limit: int = 200) -> str:
    return re.sub(r"\s+", " ", str(value or "")).strip()[:limit]


def _normalise_id(value: Any) -> str | None:
    key = re.sub(r"[^A-Z]+", "-", str(value or "").upper()).strip("-")
    key = key if key.startswith("QA-") else f"QA-{key}"
    return key if key in ITEMS else None


def parse_block(block: Any, *, duration: float | None = None) -> dict[str, Any]:
    """Lenient: keep what is well formed, drop the rest with a note.  Never raises."""
    out: dict[str, Any] = {"schema": BLOCK_SCHEMA, "notes": [], "items": {}}
    if block is None:
        return {**out, "status": "MISSING"}
    if not isinstance(block, dict):
        return {**out, "status": "MALFORMED", "notes": [f"block_not_object:{type(block).__name__}"]}
    raw = block.get("items") if isinstance(block.get("items"), dict) else block
    verification = block.get("gemini_verification")
    if isinstance(verification, list):
        out["gemini_verification"] = {}
        for row in verification:
            if not isinstance(row, dict) or not re.fullmatch(r"[GS]\d{1,3}", str(row.get("id") or "")):
                continue
            decision = _clean(row.get("decision"), 12).upper()
            scope = _clean(row.get("kb_scope"), 12).lower()
            out["gemini_verification"][str(row["id"])] = {
                "decision": decision if decision in ("CONFIRMED", "DISMISSED") else "UNSURE",
                "reason": _clean(row.get("reason")),
                **({"kb_scope": scope} if scope in ("global", "language") else {}),
                **({"kb_scope_reason": _clean(row.get("kb_scope_reason"))}
                   if scope in ("global", "language") and row.get("kb_scope_reason") else {})}
    for key, row in (raw or {}).items():
        if key == "gemini_verification":
            continue
        iid = _normalise_id(key)
        if iid is None:
            out["notes"].append(f"unknown_item:{_clean(key, 30)}")
            continue
        row = row if isinstance(row, dict) else {"verdict": row}
        verdict = _clean(row.get("verdict"), 10).upper()
        if verdict not in VERDICTS:
            out["notes"].append(f"{iid}:invalid_verdict")
            continue
        findings = []
        for pos, f in enumerate(row.get("findings") if isinstance(row.get("findings"), list) else []):
            if not isinstance(f, dict):
                continue
            entry: dict[str, Any] = {"note": _clean(f.get("note") or f.get("issue"))}
            at = _num(f.get("at_seconds") if f.get("at_seconds") is not None else f.get("t"))
            if at is not None and at >= 0 and (not duration or at <= duration + 0.5):
                entry["at_seconds"] = round(at, 3)
            window = f.get("window")
            if isinstance(window, (list, tuple)) and len(window) == 2:
                a, b = _num(window[0]), _num(window[1])
                if a is not None and b is not None and 0 <= a <= b:
                    entry["window"] = [round(a, 3), round(b, 3)]
            if "at_seconds" not in entry and "window" not in entry:
                out["notes"].append(f"{iid}.findings.{pos}:no_timestamp")
            findings.append(entry)
        if verdict == "DEFECT" and not any("at_seconds" in f or "window" in f for f in findings):
            out["notes"].append(f"{iid}:defect_without_timestamp")
        out["items"][iid] = {"verdict": verdict, "findings": findings[:12]}
    out["status"] = "OK" if not out["notes"] else "PARTIAL"
    return out


def _measured_findings(measurements: dict[str, Any]) -> list[dict[str, Any]]:
    out = []
    for row in (measurements.get("burned_text") or {}).get("hits") or []:
        out.append({"item_id": "QA-BURNED-TEXT", "at_seconds": _num(row.get("t")), "source": "MEASURED",
                    "detail": row.get("kind")})
    for row in (measurements.get("masks") or {}).get("oversized") or []:
        out.append({"item_id": "QA-OVERSIZED-MASK", "window": [row.get("start"), row.get("end")],
                    "source": "MEASURED", "detail": f"cover {row.get('area_frac')} of frame"})
    for row in (measurements.get("dialogue_tail") or {}).get("flagged") or []:
        out.append({"item_id": "QA-DIALOGUE-TAIL-CUT", "at_seconds": row.get("line_end"), "source": "MEASURED",
                    "detail": f"{row.get('flag')} gap {row.get('gap_seconds')} s"})
    for row in (measurements.get("subtitle_wrap") or {}).get("flagged") or []:
        out.append({"item_id": "QA-SUBTITLE-WRAP", "at_seconds": row.get("start"), "source": "MEASURED",
                    "detail": ",".join(row.get("reasons") or [])})
    for row in (measurements.get("lookalike_cast") or {}).get("too_similar") or []:
        out.append({"item_id": "QA-LOOKALIKE-CAST", "source": "MEASURED",
                    "detail": f"{row.get('a')}~{row.get('b')} cosine {row.get('cosine')}"})
    for row in (measurements.get("bgm") or {}).get("flagged") or []:
        out.append({"item_id": "QA-BGM-DISCONTINUOUS", "window": [row.get("start"), row.get("end")],
                    "source": "MEASURED", "detail": ",".join(row.get("reasons") or [])})
    for row in (measurements.get("s6_burn_unresolved") or {}).get("units") or []:
        out.append({"item_id": "QA-BURNED-TEXT", "source": "S6_BURN_UNRESOLVED", "unit_id": row.get("unit_id"),
                    "detail": f"{row.get('unit_id')}: kept take has {row.get('kept_take_burned_frames')} burned "
                              f"frame(s) after {row.get('retries')} retry(ies) ({row.get('reason')})"})
    for row in (measurements.get("skin_sheen") or {}).get("units") or []:
        out.append({"item_id": "QA-SKIN-SHEEN-DRIFT", "source": "S6_SKIN_SHEEN", "unit_id": row.get("unit_id"),
                    "detail": f"{row.get('unit_id')}: {','.join(row.get('reasons') or [])}"})
    edit = measurements.get("s7_edit") or {}
    for key in ("fragments", "speaker_not_speaking"):
        for row in edit.get(key) or []:
            out.append({"item_id": "QA-EDIT-FRAGMENT", "window": [row.get("start"), row.get("end")],
                        "source": "MEASURED", "detail": f"{key} {row.get('seconds')} s"
                        + (" (S7 cut)" if row.get("s7_cut") else "")})
    for row in edit.get("mid_line_cuts") or []:
        out.append({"item_id": "QA-EDIT-FRAGMENT", "at_seconds": row.get("at"), "source": "MEASURED",
                    "detail": "cut inside a line" + (" (S7 cut)" if row.get("s7_cut") else "")})
    for row in (measurements.get("silent_mouth") or {}).get("units") or []:
        out.append({"item_id": "QA-SILENT-MOUTH", "window": row.get("window"), "source": "S7_SILENT_UNIT_MUTE",
                    "unit_id": row.get("unit_id"),
                    "detail": f"{row.get('unit_id')}: {row.get('speech_seconds')} s of model voice muted (no line)"})
    for row in (measurements.get("extra_speech") or {}).get("units") or []:
        out.append({"item_id": "QA-EXTRA-SPEECH", "window": row.get("window"), "source": "MEASURED_ASR",
                    "unit_id": row.get("unit_id"),
                    "detail": f"{row.get('unit_id')}: {row.get('verdict')} extra {row.get('extra')} missing "
                              f"{row.get('missing_sentences')}"})
    for row in (measurements.get("storyboard_review") or {}).get("remaining") or []:
        out.append({"item_id": row.get("item_id") or "QA-LOCATION-CONSISTENCY", "source": "S5_STORYBOARD_REVIEW",
                    "detail": f"{','.join(row.get('shots') or [])}: {','.join(row.get('classes') or [])} "
                              f"{row.get('seen') or ''}".strip()})
    for row in processing_artifact_rows(measurements):
        out.append({"item_id": "QA-PROCESSING-ARTIFACT", "window": row.get("window"), "source": "MEASURED",
                    "unit_id": row.get("unit_id"),
                    "detail": (f"{row.get('unit_id')}: detail {row.get('relative')} of the untouched units (smeared)"
                               if row["kind"] == "OILY" else
                               f"text 「{row.get('text')}」 moved {row.get('drift_px')} px while shown")})
    for row in (measurements.get("camera_wobble") or {}).get("measured") or []:
        out.append({"item_id": "QA-CAMERA-WOBBLE", "source": "S6_CAMERA_WOBBLE", "unit_id": row.get("unit_id"),
                    "detail": f"{row.get('unit_id')}: set moved {row.get('excursion_pct')} % of the width with the "
                              f"actor ({','.join(row.get('reasons') or [])})"})
    # the local A/V evidence pack (av_evidence_pack.py, video-native final review 2026-11-19)
    pack = measurements.get("av_evidence_pack") or {}
    for row in pack.get("burned_text_runs") or []:
        out.append({"item_id": "QA-BURNED-TEXT", "window": row.get("window"), "source": "AV_PACK_OCR",
                    "detail": "GARBLED" if row.get("garbled") else "BURNED_TEXT_RUN"})
    for row in pack.get("stacked_subtitle_runs") or []:  # JA-01 E07 VU-004: the same line twice on screen
        out.append({"item_id": "QA-BURNED-TEXT", "window": row.get("window"), "source": "AV_PACK_OCR",
                    "detail": "STACKED_DUPLICATE_SUBTITLE " + " / ".join(row.get("texts") or [])})
    for row in pack.get("tail_cut_suspects") or []:
        out.append({"item_id": "QA-DIALOGUE-TAIL-CUT", "at_seconds": row.get("cut"), "source": "AV_PACK_AUDIO",
                    "detail": f"gap {row.get('gap_s')} s, {row.get('level_db')} dB at the cut"})
    if not str(pack.get("bgm_source") or "").startswith("S7"):  # S7 plan segments are already flagged above
        for row in pack.get("bgm_suspects") or []:
            out.append({"item_id": "QA-BGM-DISCONTINUOUS", "window": row.get("window"), "source": "AV_PACK_AUDIO",
                        "detail": ",".join(row.get("reasons") or [])})
    for row in pack.get("wrap_suspects") or []:
        if "PIXEL_LONE_SHORT_ROW" in (row.get("reasons") or []):
            out.append({"item_id": "QA-SUBTITLE-WRAP", "window": row.get("window"), "source": "AV_PACK_PIXELS",
                        "detail": "PIXEL_LONE_SHORT_ROW"})
    for row in (pack.get("lookalike") or {}).get("suspects") or []:
        out.append({"item_id": "QA-LOOKALIKE-CAST", "source": "AV_PACK_FACES",
                    **({"window": [row.get("start"), row.get("end")]} if row.get("start") is not None else {}),
                    "detail": f"{row.get('kind')} cosine {row.get('cosine')}"})
    return out


GEMINI_MATCH_S = 1.5


def _finding_time(f: dict[str, Any]) -> tuple[float, float] | None:
    if _num(f.get("at_seconds")) is not None:
        return float(f["at_seconds"]), float(f["at_seconds"])
    window = f.get("window") or []
    if len(window) == 2 and _num(window[0]) is not None:
        return float(window[0]), float(_num(window[1]) if _num(window[1]) is not None else window[0])
    return None


def gemini_block(gemini: dict[str, Any] | None, parsed: dict[str, Any],
                 reviewer_findings: list[dict[str, Any]]) -> dict[str, Any]:
    """The video-native pass (gemini_video_review.py) with the Codex reviewer's verdict on each finding: CONFIRMED
    (named in qa_defect_checklist.gemini_verification, or a reviewer DEFECT of the same item within GEMINI_MATCH_S),
    DISMISSED (with the reviewer's reason) or UNVERIFIED."""
    if not isinstance(gemini, dict) or not gemini:
        return {}
    verification = parsed.get("gemini_verification") or {}
    rows = []
    for f in gemini.get("findings") or []:
        decision = verification.get(str(f.get("id"))) or {}
        status = decision.get("decision")
        if status not in ("CONFIRMED", "DISMISSED"):
            near = any(r["item_id"] == f.get("item") and (_finding_time(r) or (-99, -99))[0] - GEMINI_MATCH_S
                       <= float(f.get("end") or f.get("start") or 0) and float(f.get("start") or 0)
                       <= (_finding_time(r) or (-99, -99))[1] + GEMINI_MATCH_S for r in reviewer_findings)
            status = "CONFIRMED" if near else "UNVERIFIED"
        rows.append({"id": f.get("id"), "item": f.get("item"), "window": [f.get("start"), f.get("end")],
                     "severity": f.get("severity"), "status": status, "note": _clean(f.get("description"), 160),
                     # the evidence is classified with the note by the final fix round (E04 2026-11-21)
                     **({"evidence": _clean(f.get("evidence"), 160)} if f.get("evidence") else {}),
                     **({"reviewer_reason": decision.get("reason")} if decision.get("reason") else {}),
                     **{k: decision[k] for k in ("kb_scope", "kb_scope_reason") if decision.get(k)},
                     **{k: f[k] for k in ("pass", "scope_hint") if f.get(k)}})
    checks = [{"id": c.get("id"), "gemini": c.get("decision"),
               "reviewer": (verification.get(str(c.get("id"))) or {}).get("decision"),
               "suspect": c.get("suspect")} for c in gemini.get("suspect_checks") or []]
    count = {k: sum(1 for r in rows if r["status"] == k) for k in ("CONFIRMED", "DISMISSED", "UNVERIFIED")}
    return {"status": gemini.get("status"), "reason": gemini.get("reason"), "model": gemini.get("model"),
            "cost_credits": gemini.get("cost_credits"), "findings": rows, "suspect_checks": checks[:40],
            "counts": count, "verdict": gemini.get("verdict"),
            # per-unit plan parity of pass D (2026-11-23, device 1101 E24): the final fix round's PLAN_MISMATCH input
            **({"plan_parity": gemini["plan_parity"]} if isinstance(gemini.get("plan_parity"), dict) else {})}


def routing(item_id: str, *, maskable: bool = True) -> str:
    """Where a confirmed DEFECT of this item goes: the S7 final fix round (owner 2026-11-20, final_fix_round.py)
    re-cuts the S7-fixable items for free and redoes a unit with burned text once (paid, S6); the look-alike cast
    feeds the knowledge base; an oversized mask is recorded (the cover is opt-in only since 2026-11-19)."""
    del maskable  # kept for callers: burned text is now fixed by an S6 redo, not by a cover
    if item_id == "QA-LOOKALIKE-CAST":
        return "KNOWLEDGE_BASE_AND_NEXT_EPISODE_IDENTITY_DESIGN"
    if item_id in ("QA-BURNED-TEXT", "QA-SKIN-SHEEN-DRIFT", "QA-CAMERA-WOBBLE", "QA-SILENT-MOUTH"):
        return "S6_UNIT_REDO_FINAL_FIX_ROUND"
    if item_id == "QA-PROCESSING-ARTIFACT":
        return "FINAL_FIX_ROUND_REDO_NEVER_RELEASED_AS_IS"
    if item_id == "QA-OVERSIZED-MASK":
        return "RECORDED"
    return "S7_FIXABLE_FINAL_FIX_ROUND" if ITEMS[item_id]["s7_fixable"] is True else "RECORDED"


def build_record(parsed: dict[str, Any], measurements: dict[str, Any], *, episode: str,
                 bindings: dict[str, Any] | None = None, gemini: dict[str, Any] | None = None) -> dict[str, Any]:
    """The checklist record: per item the reviewer verdict + findings and the measured flags, with routing."""
    findings: list[dict[str, Any]] = []
    for iid, row in (parsed.get("items") or {}).items():
        if row.get("verdict") != "DEFECT":
            continue
        for f in row.get("findings") or [{}]:
            findings.append({"item_id": iid, "source": "REVIEWER", **f})
    measured = _measured_findings(measurements or {})
    video = gemini_block(gemini, parsed, findings)
    items = {}
    for iid in ITEM_IDS:
        reviewer = (parsed.get("items") or {}).get(iid) or {}
        own = [f for f in findings if f["item_id"] == iid]
        flags = [f for f in measured if f["item_id"] == iid]
        status = ("DEFECT" if reviewer.get("verdict") == "DEFECT" else
                  reviewer.get("verdict") or ("MEASURED_FLAG_UNREVIEWED" if flags else "NOT_REVIEWED"))
        items[iid] = {"title_zh": ITEMS[iid]["title_zh"], "status": status, "reviewer_findings": own,
                      "measured_flags": flags[:12], "routing": routing(iid),
                      "craft_item": ITEMS[iid]["craft_item"],
                      **({"gemini_findings": [g for g in video["findings"] if g["item"] == iid][:12]}
                         if video else {})}
    defects = [iid for iid, row in items.items() if row["status"] == "DEFECT"]
    return {"schema": SCHEMA, "episode": episode, "authority": AUTHORITY, "parse": {
                "status": parsed.get("status"), "notes": parsed.get("notes") or []},
            "bindings": bindings or {}, "items": items, "defects": defects,
            "flagged_unreviewed": [iid for iid, row in items.items() if row["status"] == "MEASURED_FLAG_UNREVIEWED"],
            **({"video_review": video} if video else {}),
            **({"s6_burn_unresolved": ((measurements or {}).get("s6_burn_unresolved") or {}).get("units")}
               if ((measurements or {}).get("s6_burn_unresolved") or {}).get("units") else {}),
            # two stacked caption rows saying the same line in the final cut (post-S7 OCR, JA-01 E07 VU-004):
            # BURNED_TEXT findings (and a trigger) of the final fix round
            **({"stacked_subtitles": ((measurements or {}).get("av_evidence_pack") or {}).get("stacked_subtitle_runs")}
               if ((measurements or {}).get("av_evidence_pack") or {}).get("stacked_subtitle_runs") else {}),
            # a smeared (「油腻」) unit / drifting on-screen text (owner 2026-12-04): findings AND triggers of the final
            # fix round -- the unit is re-rendered without our processing or redone, never released as is
            **({"processing_artifacts": processing_artifact_rows(measurements)}
               if processing_artifact_rows(measurements) else {}),
            # the post-S7 edit measurement: findings (and, at S7's own cuts, a trigger) of the final fix round
            **({"s7_edit_measure": (measurements or {}).get("s7_edit")}
               if ((measurements or {}).get("s7_edit") or {}).get("counts") else {}),
            # kept S6 takes that still wobble and were NOT stabilised in S7: findings of the final fix round
            **({"s6_wobble_unresolved": [r for r in (((measurements or {}).get("camera_wobble") or {}).get(
                "unresolved") or []) if not r.get("s7_stabilized")]}
               if [r for r in (((measurements or {}).get("camera_wobble") or {}).get("unresolved") or [])
                   if not r.get("s7_stabilized")] else {}),
            # unscripted speech / a missing planned sentence measured on the final-cut ASR (1205 E17): objective
            # findings (and a trigger) of the final fix round -- never a release hold
            **({"extra_speech": ((measurements or {}).get("extra_speech") or {}).get("units")}
               if ((measurements or {}).get("extra_speech") or {}).get("units") else {}),
            # pass D's per-unit plan parity (bound to this cut with the Gemini record): NO units are PLAN_MISMATCH
            # findings of the final fix round, a P0 NO a trigger (final_fix_round.plan_parity_findings)
            **({"plan_parity": video["plan_parity"]} if (video or {}).get("plan_parity") else {}),
            **({"letterbox_measured": ((measurements or {}).get("av_evidence_pack") or {}).get("letterbox_shots")}
               if ((measurements or {}).get("av_evidence_pack") or {}).get("letterbox_shots") else {}),
            "auto_recut": {"status": "FINAL_FIX_ROUND", "note": (
                "confirmed defects go through ONE automatic final fix round (free S7 re-cut: tail guard, BGM fades, "
                "caption split; paid S6 redo of a unit with burned text), then one more review; the line never "
                "waits for the owner (final_fix_round.json)")}}


def event_specs(record: dict[str, Any]) -> list[dict[str, Any]]:
    """One knowledge-event spec per item that is a DEFECT (reviewer) or carries a measured flag: item id, routing,
    timestamps and counts only -- no text, no names, no dialogue (privacy scrub is the event layer's too)."""
    out = []
    for iid, row in (record.get("items") or {}).items():
        if row.get("status") not in ("DEFECT", "MEASURED_FLAG_UNREVIEWED"):
            continue
        times = [f.get("at_seconds") if f.get("at_seconds") is not None else (f.get("window") or [None])[0]
                 for f in (row.get("reviewer_findings") or []) + (row.get("measured_flags") or [])]
        times = sorted({round(float(t), 2) for t in times if _num(t) is not None})[:12]
        stage = "S3" if iid == "QA-LOOKALIKE-CAST" else "S7"
        out.append({"item_id": iid, "stage": stage, "failure_type": f"{FAILURE_TYPE}:{iid}",
                    "symptom": f"final review must-check {iid} ({row.get('status')}): {ITEMS[iid]['title_zh']}",
                    "evidence": {"cluster_key": f"{FAILURE_TYPE}|{iid}", "item": iid, "detail_category": iid,
                                 "failure_code": iid.replace("-", "_"), "routing": row.get("routing"),
                                 "craft_item": row.get("craft_item"), "status": row.get("status"),
                                 "detail": {"at_seconds": times,
                                            "reviewer_findings": len(row.get("reviewer_findings") or []),
                                            "measured_flags": len(row.get("measured_flags") or []),
                                            "gemini_confirmed": sum(1 for g in row.get("gemini_findings") or []
                                                                    if g.get("status") == "CONFIRMED")}}})
    return out


def checkpoint_lines(record: dict[str, Any] | None) -> list[str]:
    """The S8 owner-approval checkpoint section (markdown lines)."""
    if not isinstance(record, dict) or not record.get("items"):
        return []
    lines = ["## Final-review must-check defects (line owner 2026-11-19)", "",
             "| item | what | status | timestamps | routing |", "|---|---|---|---|---|"]
    for iid, row in record["items"].items():
        stamps = []
        for f in (row.get("reviewer_findings") or []) + (row.get("measured_flags") or []):
            if f.get("at_seconds") is not None:
                stamps.append(f"{float(f['at_seconds']):.1f}s")
            elif f.get("window") and _num(f["window"][0]) is not None:
                stamps.append(f"{float(f['window'][0]):.1f}-{float(f['window'][1] or f['window'][0]):.1f}s")
        lines.append(f"| `{iid}` | {row.get('title_zh')} | **{row.get('status')}** | "
                     f"{', '.join(stamps[:8]) or '—'} | {row.get('routing')} |")
    video = record.get("video_review") or {}
    if video:
        counts = video.get("counts") or {}
        lines += ["", f"Video-native pass ({video.get('model')}, {video.get('cost_credits')} credits, "
                      f"{video.get('status')}): {len(video.get('findings') or [])} findings -- confirmed by the reviewer "
                      f"{counts.get('CONFIRMED', 0)}, dismissed {counts.get('DISMISSED', 0)}, unverified "
                      f"{counts.get('UNVERIFIED', 0)}"]
        for g in [g for g in video.get("findings") or [] if g.get("status") != "DISMISSED"][:10]:
            window = g.get("window") or [None, None]
            lines.append(f"- `{g.get('id')}` {g.get('item')} {window[0]}-{window[1]}s {g.get('severity')} "
                         f"**{g.get('status')}**: {g.get('note')}")
    lines += s6_burn_unresolved_lines(record.get("s6_burn_unresolved"))
    if record.get("letterbox_measured"):
        lines += ["", "Letterboxed / pillarboxed shots measured in the final cut: " + ", ".join(
            f"{(r.get('window') or [0, 0])[0]}-{(r.get('window') or [0, 0])[1]}s" for r in record["letterbox_measured"])]
    lines += ["", f"S7 auto re-cut: {record.get('auto_recut', {}).get('note', '')}", ""]
    return lines


def s6_burn_unresolved_lines(units: Any) -> list[str]:
    """Checkpoint lines for units whose S6 burned-text retries did not clear the burn (QA-BURNED-TEXT)."""
    if not units:
        return []
    return ["", "`QA-BURNED-TEXT` S6 burned text unresolved after the automatic retries (best take kept, no cover): "
            + ", ".join(f"{r.get('unit_id')} ({r.get('kept_take_burned_frames')} burned frame(s), "
                        f"{r.get('retries')} retry(ies), {r.get('reason')})" for r in units)]


def craft_mapping() -> dict[str, str]:
    return {iid: row["craft_item"] for iid, row in ITEMS.items()}


def items_present(request: dict[str, Any]) -> list[str]:
    block = request.get("qa_defect_checklist_request") or {}
    return [row.get("id") for row in block.get("items") or [] if isinstance(row, dict)]
