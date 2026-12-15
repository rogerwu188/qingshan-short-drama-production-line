"""VOICE_LOCK_LAST_V1 + FILLER_SPEAKS_LINE_V1 / FILLER_NAMES_V1 (焚骨宴 E13, 2026-12-15).

1. The scene-chunk renderer deleted the man / woman voice-lock sentences (and the ACTION_KINDS_V1 rows) as soon as
   the RAW render passed 9 800 runes -- before any restatement trim had run.  E13 VU-005 / VU-006 (raw 10 749 /
   10 791) went out with no voice lock although the restatement trims alone bring both well under 9 800; VU-008 then
   failed LINE_WRONG_VOICE (a paid redo).  Now the over-budget steps are judged on the length after the regular
   h3_prompt_fit trims (the #640 ADDITION_RESERVE_V1 ones included), and the locks go last, only while still over.
2. The English contract's filler "Ashi speaks her line to Du Tuiguan." was not a _FILLER, so the writer's authored
   business never replaced it; and it named people with the cast row's pinyin english_name (Du Tuiguan, Liu Mama)
   while the rest of the prompt says Judge Du / Matron Liu.

The E13 fixtures are the real renders (cluster-2 .11, read-only copies) as they went out -- without their locks.  The
lock sentences and full eyeline clauses are put back exactly where render_unit writes them (before the speaker's
``<Subject k> (Sk), ...`` sentence; genders from the prompt's own voice definitions), then run through the new order.
"""
from __future__ import annotations

import json
import re
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
for p in (ROOT, ROOT / "tools", ROOT / "lines" / "nalu" / "runtime" / "tools"):
    if str(p) not in sys.path:
        sys.path.insert(0, str(p))

from tools import h3_burn_retry as br  # noqa: E402
from tools import h3_official_ref_prompt as official  # noqa: E402
from tools import h3_prompt_fit as fit  # noqa: E402
from tools import h3_provider_prompt_renderer as r  # noqa: E402
from tools import h3_scene_chunk as hc  # noqa: E402
from tools import redo_prompt_revision as rev  # noqa: E402
from tools import submit_giggle_video_manifest_v2 as submit  # noqa: E402

FX = ROOT / "tools" / "tests" / "fixtures" / "noncombat_e10"
LINE_MISSING = rev.LINE_QA_RULES_EN["LINE_MISSING"]
SAYS = re.compile(r" <Subject (\d+)> \(S\d+\), eyes on ([^,]+), not the lens, in the voice referenced from <Audio (\d+)>")
JUDGE_DU_LOCK = "Judge Du's line is in a man's voice, from <Audio 3>"


def _read(name: str) -> str:
    return (FX / name).read_text(encoding="utf-8")


def with_locks(name: str) -> tuple[str, list[str], list[str]]:
    """(the render as render_unit wrote it before any over-budget step, eyeline clauses, lock sentences)."""
    text = _read(name)
    labels = dict(re.findall(r"^<Subject (\d+)> is ([^,]+?), whose face", text, re.M))
    genders = {s: ("male" if "a man's voice" in words else "female") for a, s, words in re.findall(
        r"^<Audio (\d+)> is the voice-timbre reference for <Subject (\d+)> \(S\d+\), ([^\n]{0,60})", text, re.M)}
    eyelines: list[str] = []
    locks: list[str] = []

    def put_back(m: re.Match[str]) -> str:
        subject, target, audio = m.group(1), m.group(2), m.group(3)
        lock = hc.cross_gender_lock_sentence(labels[subject], subject, int(audio), genders)
        eyeline = hc.speech_eyeline(target)
        eyelines.append(eyeline)
        if lock:
            locks.append(lock)
        return (f" {lock}." if lock else "") + \
            f" <Subject {subject}> (S{subject}), {eyeline}, in the voice referenced from <Audio {audio}>"
    return SAYS.sub(put_back, text), eyelines, locks


def _first_take(name: str, kind_rows: list[str] | None = None) -> tuple[str, list[str], str]:
    raw, eyelines, locks = with_locks(name)
    for row in kind_rows or []:
        raw = raw.replace("\n\noverall_soundscape:", f" {hc._sentence(row)}\n\noverall_soundscape:", 1)
    chunk = hc.fit_chunk_text(raw, eyelines, kind_rows or [], locks)
    return chunk, locks, raw


def _locks_in(text: str, locks: list[str]) -> list[str]:
    return [lock for lock in dict.fromkeys(locks) if f" {lock}." in text]


# ------------------------------------------------------------------ 1. the locks survive the first take
@pytest.mark.parametrize("name", ["E13-VU-005_prompt_before_redo.txt", "E13-VU-006_prompt_before_burn_retry.txt"])
def test_e13_locks_stay_when_the_restatement_trims_make_room(name):
    chunk, locks, raw = _first_take(name)
    assert len(raw) > hc.LOCK_RUNE_BUDGET  # the old rule deleted every lock here
    assert len(set(locks)) == 3 and _locks_in(chunk, locks) == list(dict.fromkeys(locks))
    base, trims = fit.fit_to_budget(chunk)
    assert _locks_in(base, locks) == list(dict.fromkeys(locks))  # no restatement trim touches a lock
    assert len(base) <= hc.LOCK_RUNE_BUDGET and not set(trims) & {n for n, _ in fit.LAST_RESORT_TRIMS}
    assert base.count("<d>") == raw.count("<d>") == 4


def test_e13_vu005_first_take_numbers():
    chunk, locks, raw = _first_take("E13-VU-005_prompt_before_redo.txt")
    base, _ = fit.fit_to_budget(chunk)
    assert len(raw) == 11091 and len(base) == 9614  # 9 396 without locks: the 4 locks use 218 of the reserve


def test_e13_vu006_over_after_every_trim_drops_the_majority_lock_only():
    """The pre-fit VU-006 render is still 49 over 9 800 with all three locks after every restatement trim: exactly one
    lock gives way -- a woman's (two women speak), never the lone man's."""
    raw, eyelines, locks = with_locks("E13-VU-006_prompt_before_fit.txt")
    assert hc._trimmed_runes(hc.fit_chunk_text(raw, eyelines, [], [])) > hc.LOCK_RUNE_BUDGET
    chunk = hc.fit_chunk_text(raw, eyelines, [], locks)
    kept = _locks_in(chunk, locks)
    assert len(kept) == 2 and JUDGE_DU_LOCK in kept
    assert hc._trimmed_runes(chunk) <= hc.LOCK_RUNE_BUDGET


def test_action_kind_rows_go_before_any_lock():
    row = ("The open hand lands hard on the cheek, the head snaps aside with the force of it and the body takes half "
           "a step back")
    chunk, locks, raw = _first_take("E13-VU-006_prompt_before_burn_retry.txt", [row])
    with_row = hc.fit_chunk_text(raw, [], [], [])
    assert hc._trimmed_runes(with_row) > hc.LOCK_RUNE_BUDGET  # over with the row and every lock
    assert hc._sentence(row) not in chunk
    assert _locks_in(chunk, locks) == list(dict.fromkeys(locks))  # the kind row's runes saved every lock


def test_lock_drop_order():
    woman_a = "Ashi's line is in a woman's voice, from <Audio 1>"
    woman_b = "Matron Liu's line is in a woman's voice, from <Audio 2>"
    redo = hc.wrong_voice_lock_sentence("Ashi", 1, "a young woman's voice", "Judge Du")
    assert hc.lock_drop_order([JUDGE_DU_LOCK, woman_a, woman_b, woman_a]) == [woman_a, woman_b, JUDGE_DU_LOCK]
    assert hc.lock_drop_order([redo, woman_a])[-1] == redo


def test_under_the_budget_unchanged():
    text = _read("E12-VU-005_first_take_prompt.txt")
    assert hc.fit_chunk_text(text, ["addressing Chen Qi with eyes on Chen Qi, never into the lens"], ["x"], ["y"]) \
        == text


# ------------------------------------------------------------------ 1b. the additions still fit next to the locks
def test_e13_vu006_burn_retry_and_line_correction_fit_beside_the_locks():
    chunk, locks, _ = _first_take("E13-VU-006_prompt_before_burn_retry.txt")
    unit = {"h3_burn_retry": 1, "h3_redo_revision": {"findings": ["LINE_MISSING"], "sentences": [LINE_MISSING]}}
    out, receipt = r._with_burn_retry(unit, {"unit_id": "E13-VU-006"}, chunk, {})
    assert br.retry_sentence(1, False, False) in out and receipt["h3_burn_retry"]["sentence"] != "SKIPPED"
    assert submit.additions_missing({"task_key": "E13-VU-006", **unit}, out) == []
    assert _locks_in(out, locks) == list(dict.fromkeys(locks)) and len(out) <= fit.PROVIDER_RUNE_LIMIT


def test_e13_vu006_pre_fit_render_still_takes_its_additions():
    chunk, locks, _ = _first_take("E13-VU-006_prompt_before_fit.txt")
    unit = {"h3_burn_retry": 1, "h3_redo_revision": {"findings": ["LINE_MISSING"], "sentences": [LINE_MISSING]}}
    out, receipt = r._with_burn_retry(unit, {"unit_id": "E13-VU-006"}, chunk, {})
    assert receipt["h3_burn_retry"]["sentence"] != "SKIPPED"
    assert submit.additions_missing({"task_key": "E13-VU-006", **unit}, out) == []
    assert JUDGE_DU_LOCK in _locks_in(out, locks) and len(out) <= fit.PROVIDER_RUNE_LIMIT


@pytest.mark.parametrize("finding", ["LINE_WRONG_VOICE", "two_line_corrections"])
def test_e13_vu005_corrections_go_in_full_beside_the_locks(finding):
    chunk, locks, _ = _first_take("E13-VU-005_prompt_before_redo.txt")
    if finding == "two_line_corrections":
        revision = json.loads(_read("E13-VU-005_redo_revision.json"))["h3_redo_revision"]
    else:
        revision = {"findings": [finding], "sentences": [rev.LINE_QA_RULES_EN[finding]]}
    out, receipt = r._with_burn_retry({"h3_redo_revision": revision}, {"unit_id": "E13-VU-005"}, chunk, {})
    assert all(s in out for s in revision["sentences"]) and "mode" not in receipt["h3_redo_revision"]
    assert _locks_in(out, locks) == list(dict.fromkeys(locks)) and len(out) <= fit.PROVIDER_RUNE_LIMIT


def test_e13_vu005_final_fix_stack_fits_beside_the_locks():
    """Burn retry + two corrections + final fix (443 runes): every addition is in, the corrections in their short
    forms (the locks took 218 of the reserve) -- the make-room path, never an eviction."""
    chunk, locks, _ = _first_take("E13-VU-005_before_final_fix.txt")
    row = json.loads(_read("E13-VU-005_final_fix.json"))
    unit = {k: row[k] for k in ("h3_burn_retry", "h3_redo_revision", "h3_final_fix")}
    out, receipt = r._with_burn_retry(unit, {"unit_id": "E13-VU-005"}, chunk, {})
    assert receipt["h3_final_fix"]["sentence"] == unit["h3_final_fix"]["sentence"]
    assert br.retry_sentence(1, False, False) in out and unit["h3_final_fix"]["sentence"] in out
    assert submit.additions_missing({"task_key": "E13-VU-005", **unit}, out) == []
    assert _locks_in(out, locks) == list(dict.fromkeys(locks)) and len(out) <= fit.PROVIDER_RUNE_LIMIT


# ------------------------------------------------------------------ 2. the filler and its names
E13_FILLERS = ["Ashi speaks her line to Du Tuiguan.", "Du Tuiguan speaks his line to Ashi.",
               "Liu Mama speaks her line to Du Tuiguan."]


@pytest.mark.parametrize("act", E13_FILLERS)
def test_e13_speaks_her_line_is_a_filler(act):
    assert act in _read("E13-VU-005_prompt_before_redo.txt")
    assert hc._FILLER.search(act)
    assert official._SAYS_THE_LINE.match(act)


@pytest.mark.parametrize("act", ["Judge Du speaks to Ashi as he lays the brush down.",
                                 "She slams the desk and speaks her line.",
                                 "Ashi speaks her line slowly, pressing three fingers to the desk."])
def test_a_real_action_is_not_a_filler(act):
    assert not hc._FILLER.search(act)
    assert not official._SAYS_THE_LINE.match(act)


def test_e13_filler_uses_the_prompt_names():
    assert hc.filler_with_labels(E13_FILLERS[0], "Ashi", "Judge Du") == "Ashi speaks her line to Judge Du."
    assert hc.filler_with_labels(E13_FILLERS[1], "Judge Du", "Ashi") == "Judge Du speaks his line to Ashi."
    assert hc.filler_with_labels(E13_FILLERS[2], "Matron Liu", "Judge Du") == "Matron Liu speaks her line to Judge Du."
    assert hc.filler_with_labels("Du Tuiguan says the line to Ashi", "Judge Du", "") == \
        "Judge Du says the line to Ashi"
    bow = "Ashi bows and says the line to Du Tuiguan"  # an action around the filler words is left as written
    assert hc.filler_with_labels(bow, "Ashi", "Judge Du") == bow


def _render(mutate):
    from tools.tests import test_h3_scene_chunk as base
    import copy
    out = base.compiled()
    eng = out["eng"]
    cfg = base.sl.arm_config(base.FIXTURE, base.FIXTURE / "none")
    row = base.hc.plan_chunks(out["contract"]["shots"])[0]
    unit, plan, _ = base.sl.lab_chunk_unit(out["contract"], row, cfg, eng["english_schema"])
    unit = copy.deepcopy(unit)
    spec = next(s for s in unit["ordered_prompt_specs"] if s.get("dialogue") and
                (s.get("role_semantic_disambiguation") or {}).get("dialogue_speaker_id") == "CHAR-ASHI")
    mutate(spec["action"])
    return eng["renderer"].render_h3_prompt(unit, plan)[0], spec


def test_render_replaces_speaks_her_line_with_the_writer_business():
    def mutate(action):
        action["action_en"] = "Ashi speaks her line to Pi Jiang."  # the E13 filler shape, a pinyin addressee
    text, spec = _render(mutate)
    assert "speaks her line" not in text and "Pi Jiang" not in text
    visible = spec["action"]["performance"]["authored_en"]["visible"].rstrip(".")
    assert visible[1:] in text


def test_render_names_a_surviving_filler_with_the_prompt_label():
    def mutate(action):
        action["action_en"] = "Ashi speaks her line to Pi Jiang."
        action["performance"].pop("authored_en", None)
    text, _ = _render(mutate)
    assert "Pi Jiang" not in text
    assert "Ashi speaks her line to The Earless Leatherworker." in text
