#!/usr/bin/env python3
"""A quality redo changes the prompt -- it is never a reroll (owner 2026-12-06, 焚骨宴 E05 cost review).

E05 spent three to four near-identical rerolls per quality redo that still failed review and were then default
accepted: identity cards S3 R2-R4 (~65 cr), keyframes S5 R2 (~71 cr incl. the Codex round), video Q2 redo (~32 cr).
Every quality redo -- S3 identity cards, S5 keyframe Q1, S6 Q2 / post-gen -- now derives a REVISED prompt from the
review's specific findings before it is resubmitted:

* a targeted edit, never a rewrite: one explicit correction per failing attribute (what failed and where, in the
  reviewer's own words where the prompt language allows it, plus the attribute's correction rule), appended as one
  marked correction block that REPLACES the previous round's block (corrections never pile up);
* phrasing that contradicts a finding is first rewritten in place (``FINISH_REWRITES``: "shiny face" -> "matte
  face", 「额头泛着油光」 -> 「额头干爽」 -- the rest of the sentence, a lacquer box or a bronze mirror, stays); what
  still contradicts is removed (``CONFLICTS``: a push-in camera sentence after a push-in finding, a sweat sentence the
  rewrite cannot reach) -- whole sentences / lines only; neither ever touches a line that carries a dialogue literal
  or an ``@`` reference;
* reference selection is adjusted by the caller where the finding is about identity or costume (S3: the operator
  source photo joins the view rows; S6: the existing own-keyframe switch);
* the diff (old -> new, which finding each change addresses) is recorded with the redo;
* a revision identical to the previous prompt is NOT submitted: ``REDO_NO_PROMPT_CHANGE`` is recorded and the
  caller falls through to its existing acceptance path.

The caps and the costs of the redos are unchanged (the owner considers these redos worth doing -- they just must be
targeted).  Pure functions; no I/O except :func:`write_record`.
"""
from __future__ import annotations

import difflib
import hashlib
import json
import re
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterable

SCHEMA = "nalu.redo_prompt_revision.v1"
CHANGED = "CHANGED"
NO_CHANGE = "REDO_NO_PROMPT_CHANGE"
#: the correction block of a Chinese image prompt (S3 identity cards, S5 keyframes)
HEAD_ZH = "【返工修正（上一版审核未通过，本版逐条改正）】"
#: the correction block of an English H3 prompt (S6): one marked line, then one sentence per line
HEAD_EN = "Corrections from the review of the previous take:"
#: lines that are never removed as "contradictory": dialogue literals, @ references, block headers
PROTECTED = re.compile(r"<d>|</d>|@(?:Image|Audio|图|音)|【")


def sha256_text(text: str) -> str:
    return hashlib.sha256(str(text).encode("utf-8")).hexdigest()


def now() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


# ------------------------------------------------------------------------------------------- correction rules
#: S3 identity questionnaire key -> the correction rule (zh); the reviewer's defect / observation is quoted with it
IDENTITY_RULES_ZH: dict[str, str] = {
    "appearance_matches_script": "脸、发型、体型和标志特征严格按上文人物描述，任何一处都不得与之矛盾",
    "apparent_age_in_declared_range": "外表年龄严格落在上文设定的年龄段内，不显老也不显小",
    "sex_presentation_matches": "性别呈现严格按上文设定",
    "all_required_views_present": "本张只画本视图要求的这一个视图，且必须完整画出",
    "single_subject_no_clone_no_extra_person": "画面里只有这一个人：没有第二个人，没有重复、分身或镜像的脸",
    "identity_consistent_across_views": "与该角色其他视图是同一个人：脸型、五官比例、发型、肤色、体型完全一致，不是长得像的亲戚",
    "wardrobe_matches_bible": "服装严格按上文服装描述：外层、内层、颜色、材质、新旧和鞋，一项不改、不加不减",
    "palette_and_lighting_match_visual_culture": "色调和肤色表现严格按上文视觉文化档案；本卡仍是中性灰底、均匀柔光，不画场景灯光或场景环境",
    "no_forbidden_influence_visible": "上文禁止项一律不出现",
    "no_text_logo_watermark_or_subtitle": "画面任何位置都没有文字、字幕、标志、水印或签名",
    "framing_and_aspect_ratio_correct": "画幅与构图严格按本视图要求（头像 / 半身 / 全身）",
    "face_unobstructed_and_in_focus": "脸部无遮挡、对焦清晰、占画面足够大，可作身份参考",
    "plate_is_photographic_not_illustrated": "真实照片质感：真实皮肤微纹理、自然的不对称、有来源的光线；不要插画感、塑料感、磨皮或美颜滤镜",
}
#: S5 keyframe questionnaire key -> the correction rule (zh)
KEYFRAME_RULES_ZH: dict[str, str] = {
    "shows_entry_state_only": "只画本镜开始时的状态：动作还没发生，道具、姿态、人物位置都是开场的样子",
    "cast_exactly_as_declared": "画面里的人物严格是本镜声明的在场人物，不多不少，没有路人或分身",
    "screen_slots_and_depth_planes_match": "每个人站在本镜声明的画面位置和前后景层次上，不调换",
    "props_exactly_as_declared": "道具严格按本镜声明：该有的都在、状态正确，不多出未声明的道具",
    "space_anchors_match": "空间参照（门、窗、家具、陈设）严格按本场的位置关系",
    "camera_framing_and_axis_match": "景别、机位和轴线严格按本镜的摄影描述",
    "lighting_palette_and_time_match": "光线、色调和时间（昼夜）严格按本场描述",
    "wardrobe_matches_bible": "服装严格按身份参考与上文服装描述，颜色、层次、材质一致",
    "no_anachronism_from_closed_set": "不出现任何不属于这个时代的物件",
    "no_burned_in_text_or_subtitle": "画面任何位置都没有文字、字幕、标志或水印",
    "each_visible_character_identity_recognisable": "每个人严格保持自己身份参考图的脸、发型和体型，脸清楚可认，不借用别人的脸",
    "action_role_topology_readable": "谁对谁做动作一眼能看懂：施动者和受动者的位置、朝向按本镜描述",
    "no_freeze_reset_or_replay_cue": "画面是本镜开场的一瞬间，不是上一镜结束或重复的画面",
}
#: a Q1 registered gate that failed -> the correction rule (zh) when the review item names no question
KEYFRAME_GATE_RULES_ZH: dict[str, str] = {
    "SCENE-AUTHORITY-LOCK": "场景、陈设和空间参照严格按本场声明",
    "ACTION-SHOT-DESIGN-AND-STATE-HANDOFF": "只画本镜开场状态，动作的施动者、受动者和道具状态按本镜描述",
    "CHARACTER-IDENTITY-ADMISSION": "每个人严格保持自己身份参考图的脸、发型和体型",
    "PERIOD-ANACHRONISM-LOCK": "不出现任何不属于这个时代的物件",
}
#: S6 Q2 / post-gen failure -> the English correction (H3 prompts are English); the six original findings keep the
#: wording of h3_provider_english_contract.REDO_FINDING_SENTENCES (``en_sentence`` prefers those)
Q2_RULES_EN: dict[str, str] = {
    "letterbox": ("The picture fills the whole vertical frame edge to edge: no black bars, borders or letterbox bands "
                  "at the top, bottom or sides."),
    "face_count": ("Exactly the declared people appear, each exactly once: no duplicated, cloned or extra person and "
                   "no second copy of any face anywhere in the frame."),
    "wrong_face": ("Each declared person keeps exactly the face, hair and build of their own identity reference image; "
                   "nobody takes another person's face."),
    "speaker_framing": ("The person who speaks is the one framed and visible while speaking, facing the camera side, "
                        "with the face clearly readable."),
    "role_reversed": ("Each action is done by the person the shot names and received by the person it names; the "
                      "roles are never swapped."),
    "wrong_location": ("The whole clip stays in the scene's declared location with its declared set and furniture; "
                       "the place never changes to somewhere else."),
    "anachronism": ("Nothing modern appears: no modern object, material, fixture or clothing anywhere in the frame; "
                    "every object belongs to the story's period."),
}
_SHINE = r"\b(?:glossy|glistening|dewy|shiny|shining|oily|greasy|wet-looking|slick)\b"
# a skin word is a body part, not a prop's "face of a clock" / "hair-pin" (agent-pool trial t_7a3320949a124697)
_SKIN_END = r"(?! (?:of|pin|pins|clip|clips|mask|masks)\b|-)"
_SKIN = (r"\b(?:skin|face|faces|forehead|foreheads|cheeks?|complexion|hair|brow|brows|nose|lips?|chin|jaw|neck|"
         r"temples?)\b" + _SKIN_END)

# SKIN_FINISH_REWRITE_V1 (agent-pool trial t_7a3320949a124697, 2026-12-14): the finish word is rewritten in place,
# never the whole sentence -- "She holds a glossy box against her oily forehead and raises a shiny mirror." keeps the
# box and the mirror.  The finish binds to its subject ("its shiny face" is a prop's).
_SKIN_RW = r"(?:skin|complexion|forehead|brow|face|nose|cheeks?|chin|hair|hairline|scalp)"
_SHEEN_RW = r"(?:glossy|glistening|dewy|shiny|shining|greasy|sweat(?:y|-sheened)|oily|wet-looking)"
_FINISH_RW = rf"{_SHEEN_RW}(?:,? (?:and |or )?{_SHEEN_RW})*"
_SKIN_ZH = r"(?:皮肤|肌肤|额头|额角|脸颊|脸部|脸上|脸|面部|鼻尖|鼻子|头发|发丝)"
_SHEEN_ZH = r"(?:泛着油光|泛油光|油光|出汗|汗津津|湿润)"
_FLAWLESS_ZH = r"(?:完美无瑕|光洁无瑕)"
#: failure key -> (pattern, replacement) rewritten in place before CONFLICTS; group 1, when present, keeps the subject
FINISH_REWRITES: dict[str, tuple[tuple[str, str], ...]] = {
    "skin_sheen": (
        (rf"(?<!its )\b{_FINISH_RW}(?= (?:{_SKIN_RW}|(?:black|dark|long) hair){_SKIN_END}\b)", "matte"),
        (rf"(?<!its )\b({_SKIN_RW} (?:is|are|was|were|looks?|looked|appears?|appeared|seems?|seemed) (?:slightly |very |still )?){_FINISH_RW}\b", r"\1matte"),
        (rf"(?<!\bof )\b(?:sweat|(?:an? )?(?:oily )?sheen) on ((?:her |his |their |the )?{_SKIN_RW}){_SKIN_END}\b",
         r"\1"),
        (rf"{_SHEEN_ZH}(?=的?{_SKIN_ZH})|({_SKIN_ZH}){_SHEEN_ZH}", r"\1干爽"),
    ),
    "plate_is_photographic_not_illustrated": (
        (rf"{_FLAWLESS_ZH}(?=的?{_SKIN_ZH})|({_SKIN_ZH}){_FLAWLESS_ZH}", r"\1自然"),
    ),
}
#: "matte with sweat" reads wrong: the cause of the old finish goes with it
_MATTE_TAIL = re.compile(r"\b(matte),? (?:with|from) (?:sweat|oil|grease)\b", re.I)
#: failure / question key -> patterns of phrasing that contradicts the correction (removed line / sentence-wise)
CONFLICTS: dict[str, tuple[str, ...]] = {
    # SKIN_SHEEN_SCOPE_V1 (焚骨宴 E12 VU-008, 2026-12-14): "its broken edge worn shiny" on the ebony tally card was
    # removed with the whole Props clause (shape, carving, scorch mark gone) -- a shine word is a skin phrase only
    # next to skin / face / hair; sweat is always skin
    "skin_sheen": (r"\bsweat(?:y|ing|s|-sheened)?\b",
                   _SHINE + r"\s+(?:[\w-]+\s+){0,2}" + _SKIN,
                   # within the skin word's own clause: "her oily forehead and raises a shiny mirror" is two
                   _SKIN + r"(?:\s+(?!(?:and|or|but|while|as|then)\b)[\w-]+){0,4}?\s+" + _SHINE,
                   r"(?:脸|额|面颊|面孔|皮肤|鼻|颊|肌肤)[^，。；]{0,6}油光|油光[^，。；]{0,4}(?:脸|额|面颊|面孔|皮肤|鼻|颊|肌肤)|"
                   r"出汗|汗津津|湿润的皮肤"),
    "push_in": (r"\b(?:push(?:es|ing)? in|dolly in|zoom(?:s|ing)? in|creep(?:s|ing)? closer)\b",),
    # 完美无瑕 / 光洁无瑕 of skin are rewritten (FINISH_REWRITES); a flawless jade stays
    "plate_is_photographic_not_illustrated": (r"瓷肌|磨皮|精致妆容|网红脸",),
    "no_text_logo_watermark_or_subtitle": (r"写着|题字|招牌上的字|字样",),
    "no_burned_in_text_or_subtitle": (r"写着|题字|招牌上的字|字样",),
    "silent_speech": (r"\b(?:murmur(?:s|ing)?|whisper(?:s|ing)?|mouth(?:s|ing)? words?)\b",),
}


def en_sentence(code: str) -> str:
    """The English correction of an S6 failure code ('' when none)."""
    code = str(code or "").strip().lower()
    try:
        import h3_provider_english_contract as _en  # noqa: PLC0415 - same directory
        if code in _en.REDO_FINDING_SENTENCES:
            return _en.REDO_FINDING_SENTENCES[code]
    except Exception:  # noqa: BLE001 - the local table still answers
        pass
    return Q2_RULES_EN.get(code, "")


def _clip(text: Any, n: int = 160) -> str:
    out = re.sub(r"\s+", " ", str(text or "")).strip()
    return out if len(out) <= n else out[: n - 1] + "…"


def review_corrections(item: dict[str, Any] | None, rules: dict[str, str]) -> list[dict[str, str]]:
    """Corrections (zh) of one submitted VLM review item (identity / keyframe): one per failed / uncertain question
    and one per blocking defect, each naming what failed (the reviewer's words) and the rule that corrects it.
    [{finding, sentence}], in a stable order, de-duplicated."""
    item = item or {}
    out: list[dict[str, str]] = []
    defects = [d for d in item.get("defects") or [] if isinstance(d, dict)]
    failed = [str(k) for k in (item.get("failed_answers") or [])] + [str(k) for k in item.get("uncertain_answers") or []]
    used: set[str] = set()
    for key in dict.fromkeys(failed):
        rule = rules.get(key)
        hit = next((d for d in defects if str(d.get("question") or d.get("maps_to") or "") == key), None)
        said = _clip((hit or {}).get("description") or "")
        if not rule and not said:
            continue
        out.append({"finding": key, "sentence": (f"上一版：{said}。" if said else "") + (f"本版必须：{rule}。" if rule
                                                                                       else "本版必须改正这一点。")})
        if hit is not None:
            used.add(id(hit))
    for d in defects:
        if id(d) in used or str(d.get("severity") or "").upper() in ("P2", "ADVISORY"):
            continue
        said = _clip(d.get("description") or d.get("code") or "")
        if said:
            out.append({"finding": str(d.get("code") or "DEFECT"), "sentence": f"上一版：{said}。本版必须改正这一点。"})
    if not out and str(item.get("verdict") or "").upper() == "REJECT" and item.get("observation"):
        out.append({"finding": "OBSERVATION", "sentence": f"上一版：{_clip(item['observation'], 220)}。本版必须改正这一点。"})
    seen: set[str] = set()
    return [c for c in out if not (c["sentence"] in seen or seen.add(c["sentence"]))]


#: SCENE_CHUNK per-line QA finding kind -> the English correction (S6 line-QA redo)
LINE_QA_RULES_EN: dict[str, str] = {
    "LINE_WRONG_VOICE": ("Every line is voiced only by the person its dialogue tag names, in that person's own "
                         "reference voice; nobody else speaks it and the speakers never swap lines."),
    "LINE_MISSING": "Every written line is spoken in full and in its written order; no line is skipped or cut short.",
    "LINE_EXTRA_SPEECH": ("Only the written lines are spoken: nothing is said before, between or after them, and no "
                          "stage direction is read aloud."),
}


#: REDO_REVISION_COMPACT_V1 (焚骨宴 E13-VU-005, 2026-12-15): the short form of a correction, used only when a long
#: SCENE_CHUNK prompt has no room for any full sentence even after the boilerplate trims (9 924 of 10 000 runes left
#: 76).  Without it the redo revision was SKIPPED and the submitter rightly refused the same request again, which
#: stopped S6.  Keyed by the finding code; a finding without a short form simply has none.
HEAD_COMPACT_EN = "Fix:"
COMPACT_EN: dict[str, str] = {
    "LINE_MISSING": "Speak every written line in full, in order.",
    "LINE_EXTRA_SPEECH": "Say nothing but the written lines.",
    "LINE_WRONG_VOICE": "Each line only in its tagged speaker's voice.",
}


def compact_sentences(findings: Iterable[str] | None) -> list[str]:
    """The short forms (COMPACT_EN) of a revision's finding codes, in order, without repeats."""
    out: list[str] = []
    for f in findings or []:
        s = COMPACT_EN.get(str(f or "").split(":", 1)[0].upper())
        if s and s not in out:
            out.append(s)
    return out


def line_qa_corrections(findings: Iterable[str]) -> list[dict[str, str]]:
    """Corrections (en) of an S6 SCENE_CHUNK line-QA redo; findings look like ``LINE_WRONG_VOICE:<shot>:<char>``."""
    out = []
    for f in findings or []:
        kind = str(f).split(":", 1)[0].upper()
        if kind in LINE_QA_RULES_EN and not any(c["finding"] == kind for c in out):
            out.append({"finding": kind, "sentence": LINE_QA_RULES_EN[kind], "detail": str(f)[:200]})
    return out


def s6_unit_revision(state: dict[str, Any] | None, unit_id: str) -> dict[str, Any] | None:
    """The ``h3_redo_revision`` {findings, sentences} of an S6 unit from the wave state: the Q2 / post-gen redo's
    recorded revision, else the latest line-QA redo attempt's findings.  None when the unit has no revision."""
    state = state or {}
    rev = ((state.get("q2_auto_redo") or {}).get(unit_id) or {}).get("prompt_revision") or {}
    findings: list[str] | None = None
    if rev.get("status") == CHANGED and rev.get("corrections"):
        corr = rev["corrections"]
    else:
        attempts = ((state.get("s6_burn_retry") or {}).get(unit_id) or {}).get("attempts") or []
        findings = next((a.get("line_qa_findings") for a in reversed(attempts) if a.get("line_qa_findings")), None)
        corr = line_qa_corrections(findings or [])
    if not corr:
        return None
    out = {"findings": [c.get("finding") for c in corr], "sentences": [c.get("sentence") for c in corr]}
    voice = wrong_voice_lines(findings)
    if voice:  # the chunk renderer binds each of these lines to its own voice (WRONG_VOICE_REDO_V1)
        out["voice_lines"] = voice
    return out


def wrong_voice_lines(findings: Iterable[str] | None) -> list[dict[str, str]]:
    """[{shot_id, heard}] of the ``LINE_WRONG_VOICE:<shot>:<heard speaker>`` findings (WRONG_VOICE_REDO_V1, owner
    2026-12-08: 焚骨宴 E07 spent 55 cr on five wrong-voice re-rolls and fixed none -- a redo names each such line's
    own voice, gender, <Audio N> and persona instead of re-rolling the same prompt)."""
    out: list[dict[str, str]] = []
    for f in findings or []:
        parts = str(f).split(":")
        if parts[0] == "LINE_WRONG_VOICE" and len(parts) >= 2 and parts[1] and \
                not any(r["shot_id"] == parts[1] for r in out):
            out.append({"shot_id": parts[1], "heard": parts[2] if len(parts) >= 3 else ""})
    return out


def keyframe_corrections(row: dict[str, Any] | None, item: dict[str, Any] | None) -> list[dict[str, str]]:
    """Corrections (zh) of a Q1-rejected keyframe: the review item's failed questions / defects, plus the rule of
    every registered gate the Q1 row records as not passing (``failures`` / ``gate_stdout``) that the review item
    did not already cover."""
    out = review_corrections(item, KEYFRAME_RULES_ZH)
    text = " ".join(str(x) for x in (row or {}).get("failures") or []) + " " + str((row or {}).get("gate_stdout") or "")
    for gate, rule in KEYFRAME_GATE_RULES_ZH.items():
        if f"not_pass:{gate}" in text and not any(rule in c["sentence"] for c in out):
            out.append({"finding": gate, "sentence": f"本版必须：{rule}。"})
    return out


def q2_corrections(failures: Iterable[str], evidence: dict[str, Any] | None = None) -> list[dict[str, str]]:
    """Corrections (en) of an S6 Q2 / post-gen redo: one per failure code that has an English correction.  The
    reviewer's observation stays in the record (``evidence``), not in the English provider prompt."""
    out = []
    for code in dict.fromkeys(str(f).strip().lower() for f in failures or []):
        sentence = en_sentence(code)
        if sentence:
            out.append({"finding": code, "sentence": sentence,
                        **({"observation": _clip((evidence or {}).get(code), 300)}
                           if (evidence or {}).get(code) else {})})
    return out


# ------------------------------------------------------------------------------------------------ the edit
def strip_block(text: str, head: str) -> str:
    """``text`` without an earlier correction block (the block is the prompt's tail from its head line on)."""
    idx = text.find(head)
    if idx < 0:
        return text
    return text[:idx].rstrip() + "\n"


def _rewrite_finishes(line: str, finishes: list[tuple[str, re.Pattern[str], str]],
                      rows: list[dict[str, str]]) -> str:
    """``line`` with every FINISH_REWRITES match replaced in place; one row per replacement.  A replacement keeps the
    capital of what it replaces ("Oily skin" -> "Matte skin", "Sweat on his brow" -> "His brow") and "matte with
    sweat" loses its "with sweat"."""
    before = len(rows)
    for finding, rx, repl in finishes:
        def sub(m: re.Match[str], finding: str = finding, repl: str = repl) -> str:
            new = m.expand(repl)
            new = _MATTE_TAIL.sub(r"\1", new)
            if m[0][:1].isupper() and new[:1].islower():
                new = new[:1].upper() + new[1:]
            rows.append({"finding": finding, "removed": m[0], "rewritten": new})
            return new
        line = rx.sub(sub, line)
    if len(rows) > before:
        line = _MATTE_TAIL.sub(r"\1", line)
    return line


def remove_conflicts(text: str, findings: Iterable[str]) -> tuple[str, list[dict[str, str]]]:
    """Rewrite a contradicting finish in place (``FINISH_REWRITES``), then remove the lines (or, inside a long line,
    the sentences) whose phrasing still contradicts a finding's correction (``CONFLICTS``).  A protected line
    (dialogue literal, @ reference, block header) is never touched.  (text, rows: {finding, removed[, rewritten]})."""
    keys = list(dict.fromkeys(findings))
    pats = [(f, re.compile(p, re.I)) for f in keys for p in CONFLICTS.get(f, ())]
    finishes = [(f, re.compile(p, re.I), r) for f in keys for p, r in FINISH_REWRITES.get(f, ())]
    if not pats and not finishes:
        return text, []
    removed: list[dict[str, str]] = []
    out_lines = []
    for line in text.split("\n"):
        if PROTECTED.search(line) or not line.strip():
            out_lines.append(line)
            continue
        line = _rewrite_finishes(line, finishes, removed)
        # sentences keep their own punctuation and the whitespace after it
        pieces = [x for x in re.split(r"(?<=[.!?。！？；;])(?=\s|[^\s])", line) if x]
        kept = []
        for piece in pieces:
            hit = next((f for f, rx in pats if rx.search(piece)), None)
            if hit:
                removed.append({"finding": hit, "removed": piece.strip()})
            else:
                kept.append(piece)
        if len(kept) == len(pieces):
            out_lines.append(line)
        elif "".join(kept).strip():
            out_lines.append("".join(kept).strip())
    return "\n".join(out_lines), removed


def revise(old_text: str, corrections: list[dict[str, str]], *, head: str,
           conflict_findings: Iterable[str] = ()) -> dict[str, Any]:
    """The revised prompt: ``old_text`` without the previous correction block and without the phrasing that
    contradicts the findings, plus one correction block (one line per correction).  ``status`` = CHANGED or
    REDO_NO_PROMPT_CHANGE (the result is byte-identical to ``old_text``); ``changes`` maps every added / removed line
    to its finding; ``diff`` is the unified line diff."""
    base = strip_block(old_text, head)
    base, removed = remove_conflicts(base, conflict_findings or [c["finding"] for c in corrections])
    # a correction the prompt already states (e.g. a renderer's own redo sentence) is not repeated
    corrections = [c for c in corrections if c["sentence"] not in base]
    body = base.rstrip("\n")
    if corrections:
        bullet = "- " if head == HEAD_ZH else ""
        body += "\n\n" + head + "\n" + "\n".join(bullet + c["sentence"] for c in corrections)
    new_text = body + "\n"
    if new_text.strip() == old_text.strip():
        new_text = old_text
    diff = [ln for ln in difflib.unified_diff(old_text.splitlines(), new_text.splitlines(), lineterm="", n=0)
            if ln.startswith(("+", "-")) and not ln.startswith(("+++", "---"))]
    changes = [{"finding": c["finding"], "added": c["sentence"]} for c in corrections
               if c["sentence"] not in old_text] + removed
    status = NO_CHANGE if new_text == old_text else CHANGED
    return {"schema": SCHEMA, "status": status, "text": new_text, "old_sha256": sha256_text(old_text),
            "new_sha256": sha256_text(new_text), "changes": changes, "diff": diff[:120]}


def record_row(result: dict[str, Any], **extra: Any) -> dict[str, Any]:
    """The redo record row of a revision (no prompt text, only shas, changes and diff)."""
    return {"status": result["status"], "old_prompt_sha256": result["old_sha256"],
            "new_prompt_sha256": result["new_sha256"], "changes": result["changes"], "diff": result["diff"],
            "at": now(), **extra}


#: <prompt_dir>/../identity_redo_revisions.json: subject -> the identity review's corrections (S3 redo policy)
IDENTITY_POLICY_NAME = "identity_redo_revisions.json"
#: identity card redo rounds per subject per episode (the documented cap: a second failed creative redo is accepted)
IDENTITY_REDO_MAX = 2


def identity_policy_path(prompt_dir: Path | str) -> Path:
    return Path(prompt_dir).parent / IDENTITY_POLICY_NAME


def identity_redo_for(prompt_dir: Path | str | None, subject_id: str) -> dict[str, Any] | None:
    """The active identity redo revision of ``subject_id`` ({round, suffix, corrections, dual_reference}) or None."""
    if prompt_dir is None:
        return None
    try:
        data = json.loads(identity_policy_path(prompt_dir).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    row = (data.get("subjects") or {}).get(subject_id)
    return row if isinstance(row, dict) and row.get("corrections") and row.get("status") == CHANGED else None


def write_record(path: Path, key: str, row: dict[str, Any]) -> None:
    """Append ``row`` to ``path``'s ``rows[key]`` history (the redo record of S3 / S5)."""
    path = Path(path)
    try:
        data = json.loads(path.read_text(encoding="utf-8")) if path.is_file() else {}
    except (OSError, ValueError):
        data = {}
    data.setdefault("schema", SCHEMA)
    data.setdefault("rows", {}).setdefault(str(key), []).append(row)
    data["updated_at"] = now()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
