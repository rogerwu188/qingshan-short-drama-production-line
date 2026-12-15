"""ADDITION_RESERVE_V1 (焚骨宴 E13 S6, 2026-12-15) on real E12 / E13 prompts.

E13 alone stopped S6 four times on the same cause (#621 #627 #635 #639; E10 before it: #598 #599): the first take
used the whole 10 000-rune provider limit, so every later addition -- an S6 line-QA correction, the burned-text retry
sentence, a final-fix sentence -- had to evict another one or wait for an ad-hoc trim.  Now every unit's base prompt is
compiled to the limit less a reserve (600, from the measured E13 addition stacks: 211 / 268 / 323 / 443) with the
regular h3_prompt_fit trims -- restated boilerplate first, then restatements -- so the additions fit next to each
other.  The last-resort trims and the short-form fallbacks stay as the safety net.

Fixtures are the real renders copied read-only from cluster-2 .11: E13-VU-005 (10 749 runes) / E13-VU-006 (10 791 and
10 562 before its burn retry) and E12-VU-005's first-take prompt (9 261, A_原提示词).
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
from tools import h3_prompt_fit as fit  # noqa: E402
from tools import h3_provider_prompt_renderer as r  # noqa: E402
from tools import redo_prompt_revision as rev  # noqa: E402
from tools import submit_giggle_video_manifest_v2 as submit  # noqa: E402

FX = ROOT / "tools" / "tests" / "fixtures" / "noncombat_e10"
RESERVE_TRIMS = {"SUMMARY_VOICES_REPEAT", "PLATE_SHOTS_REPEAT", "SPEAKS_LINE_TO_REPEAT", "HELD_PROP_PLACE_REPEAT",
                 "ONLY_SPEAKER_REPEAT"}


def _read(name: str) -> str:
    return (FX / name).read_text(encoding="utf-8")


def _story(text: str) -> list[str]:
    """What no trim may touch: dialogue spans, delivery / action / end rows, the subject and voice identities."""
    rows = re.findall(r"<d>.*?</d>|Delivery: [^.]+\.|While [^.]+\.|By the end of [^.]+\.", text, flags=re.S)
    idents = re.findall(r"^<Subject \d+> is [^\n]+$", text, flags=re.M)
    voices = [re.sub(r", with the same timbre, pitch and age\.$", "", v)
              for v in re.findall(r"^<Audio \d+> is the voice-timbre reference[^\n]+$", text, flags=re.M)]
    return rows + idents + voices


def _e13_vu005_final_fix_unit() -> dict:
    row = json.loads(_read("E13-VU-005_final_fix.json"))
    return {k: row[k] for k in ("h3_burn_retry", "h3_redo_revision", "h3_final_fix")}


LINE_MISSING = rev.LINE_QA_RULES_EN["LINE_MISSING"]


# ------------------------------------------------------------------ the first take: compiled to limit - reserve
@pytest.mark.parametrize("name", ["E13-VU-005_prompt_before_redo.txt", "E13-VU-006_prompt_before_fit.txt",
                                  "E13-VU-006_prompt_before_burn_retry.txt"])
def test_e13_first_take_keeps_every_story_piece(name):
    text = _read(name)
    out, trims = fit.fit_to_budget(text)
    assert len(out) < len(text) and trims
    assert not set(trims) & {n for n, _ in fit.LAST_RESORT_TRIMS}  # the last resort stays for the final render
    assert fit.protected_tokens(out) == fit.protected_tokens(text)
    for piece in _story(text):
        assert piece in out, piece[:80]
    assert out.count("<d>") == text.count("<d>")


def test_e13_vu005_first_take_fits_the_budget():
    text = _read("E13-VU-005_prompt_before_redo.txt")
    assert len(text) == 10749
    out, trims = fit.fit_to_budget(text)
    assert len(out) <= fit.first_take_budget() == 9400
    assert trims[-1] in RESERVE_TRIMS


def test_e13_vu006_first_take_spends_only_restatements_and_reports_the_rest():
    """VU-006's irreducible story is 9 637 runes: the budget never cuts story to reach 9 400; the receipt says so."""
    text = _read("E13-VU-006_prompt_before_fit.txt")
    out, receipt = r._fit_reserve({"unit_id": "E13-VU-006"}, text, {})
    note = receipt["h3_addition_reserve"]
    assert note["runes_before"] == 10791 and note["runes_after"] == len(out)
    assert note["over_budget"] == len(out) - 9400 > 0
    assert len(out) + 323 <= fit.PROVIDER_RUNE_LIMIT  # its real burn retry + line correction still fit


def test_e12_first_take_under_the_budget_is_byte_identical():
    text = _read("E12-VU-005_first_take_prompt.txt")
    assert len(text) == 9261
    assert fit.fit_to_budget(text) == (text, [])
    assert r._with_burn_retry({}, {"unit_id": "E12-VU-005"}, text, {}) == (text, {})


def test_reserve_zero_restores_the_old_render(monkeypatch):
    text = _read("E13-VU-005_prompt_before_redo.txt")
    monkeypatch.setenv("NALU_H3_ADDITION_RESERVE", "0")
    assert fit.first_take_budget() == fit.PROVIDER_RUNE_LIMIT
    out, receipt = r._with_burn_retry({}, {"unit_id": "E13-VU-005"}, text, {})
    assert "h3_addition_reserve" in receipt and len(out) <= fit.PROVIDER_RUNE_LIMIT  # trimmed only to the limit
    assert len(out) > 9400


# ------------------------------------------------------------------ additions fit next to each other
def test_e13_vu005_line_corrections_go_in_full():
    """#621: the two line-QA corrections were SKIPPED (then squeezed into short forms).  Both fit in full now."""
    text = _read("E13-VU-005_prompt_before_redo.txt")
    unit = {"h3_redo_revision": json.loads(_read("E13-VU-005_redo_revision.json"))["h3_redo_revision"]}
    out, receipt = r._with_burn_retry(unit, {"unit_id": "E13-VU-005"}, text, {})
    assert receipt["h3_redo_revision"]["status"] == "CHANGED" and "mode" not in receipt["h3_redo_revision"]
    assert all(s in out for s in unit["h3_redo_revision"]["sentences"]) and rev.HEAD_EN in out
    assert len(out) <= fit.PROVIDER_RUNE_LIMIT
    assert submit.additions_missing({"task_key": "E13-VU-005", **unit}, out) == []


def test_e13_vu006_burn_retry_and_full_line_correction_both_go_in():
    """#627 / #635: the burn-retry sentence had no room next to the line correction."""
    text = _read("E13-VU-006_prompt_before_burn_retry.txt")
    unit = {"h3_burn_retry": 1, "h3_redo_revision": {"findings": ["LINE_MISSING"], "sentences": [LINE_MISSING]}}
    out, receipt = r._with_burn_retry(unit, {"unit_id": "E13-VU-006"}, text, {})
    assert receipt["h3_burn_retry"]["sentence"] == br.retry_sentence(1, False, False) and \
        br.retry_sentence(1, False, False) in out
    assert LINE_MISSING in out and "mode" not in receipt["h3_redo_revision"]
    assert len(out) <= fit.PROVIDER_RUNE_LIMIT and "h3_prompt_fit" not in receipt  # no last-resort trim needed
    assert submit.additions_missing({"task_key": "E13-VU-006", **unit}, out) == []


def test_e13_vu005_final_fix_keeps_both_full_corrections_and_the_burn_retry():
    """#639: the final-fix sentence evicted both earlier corrections.  Now nothing gives way."""
    text = _read("E13-VU-005_before_final_fix.txt")
    unit = _e13_vu005_final_fix_unit()
    out, receipt = r._with_burn_retry(unit, {"unit_id": "E13-VU-005"}, text, {})
    assert receipt["h3_final_fix"]["sentence"] == unit["h3_final_fix"]["sentence"]
    assert "made_room" not in receipt["h3_final_fix"]
    assert all(s in out for s in unit["h3_redo_revision"]["sentences"])
    assert rev.HEAD_COMPACT_EN + "\n" not in out
    assert br.retry_sentence(1, False, False) in out and unit["h3_final_fix"]["sentence"] in out
    assert len(out) <= fit.PROVIDER_RUNE_LIMIT
    assert submit.additions_missing({"task_key": "E13-VU-005", **unit}, out) == []
    for token in fit.protected_tokens(text):
        assert token in out


def test_e13_wrong_voice_correction_fits_in_full():
    """E13 VU-008's LINE_WRONG_VOICE correction (the longest line-QA sentence) on the VU-005 shape."""
    text = _read("E13-VU-005_prompt_before_redo.txt")
    sentence = rev.LINE_QA_RULES_EN["LINE_WRONG_VOICE"]
    unit = {"h3_redo_revision": {"findings": ["LINE_WRONG_VOICE"], "sentences": [sentence]}}
    out, receipt = r._with_burn_retry(unit, {"unit_id": "E13-VU-005"}, text, {})
    assert sentence in out and "mode" not in receipt["h3_redo_revision"]


def test_e12_first_take_takes_its_redo_and_final_fix_in_full():
    """E12 VU-005: the Q2 invented-person redo and the paid final fix (skin) of E12, on its real first-take prompt."""
    text = _read("E12-VU-005_first_take_prompt.txt")
    e10 = json.loads(_read("E10-VU-001_final_fix.json"))
    q2 = "Only Ashi, Chen Qi and the gate guard appear anywhere in this unit; no other person enters the frame."
    unit = {"h3_redo_revision": {"findings": ["invented_person"], "sentences": [q2]},
            "h3_final_fix": e10["h3_final_fix"]}
    out, receipt = r._with_burn_retry(unit, {"unit_id": "E12-VU-005"}, text, {})
    assert q2 in out and e10["h3_final_fix"]["sentence"] in out
    assert "made_room" not in receipt["h3_final_fix"] and len(out) <= fit.PROVIDER_RUNE_LIMIT


def test_reserve_holds_every_measured_e13_stack():
    """The reserve is the measured E13 addition stacks plus margin (each stack's net runes over its fitted base)."""
    stacks = [
        ("E13-VU-005_prompt_before_redo.txt",
         {"h3_redo_revision": json.loads(_read("E13-VU-005_redo_revision.json"))["h3_redo_revision"]}),
        ("E13-VU-006_prompt_before_burn_retry.txt",
         {"h3_burn_retry": 1, "h3_redo_revision": {"findings": ["LINE_MISSING"], "sentences": [LINE_MISSING]}}),
        ("E13-VU-005_before_final_fix.txt", _e13_vu005_final_fix_unit()),
    ]
    for name, unit in stacks:
        base, _ = fit.fit_to_budget(_read(name))
        with pytest.MonkeyPatch.context() as mp:
            mp.setattr(r, "_PROVIDER_RUNE_LIMIT", 10 ** 6)
            mp.setattr(fit, "first_take_budget", lambda: 10 ** 6)
            grown, _ = r._with_burn_retry(unit, {"unit_id": "x"}, base, {})
        assert 0 < len(grown) - len(base) <= fit.ADDITION_RESERVE_RUNES, name


# ------------------------------------------------------------------ each new trim drops a restatement only
def test_summary_voices_needs_every_voice_defined():
    text = ("<Audio 1> is the voice-timbre reference for <Subject 1> (S1), a voice.\n"
            "summary: A scene. <Subject 1> (S1) speak in turn; <Audio 1> and <Audio 2> give the voices.")
    assert fit._summary_voices(text) == text  # <Audio 2> has no definition line
    two = text.replace("summary:", "<Audio 2> is the voice-timbre reference for <Subject 2> (S2), b.\nsummary:")
    assert fit._summary_voices(two).endswith("(S1) speak in turn.")


def test_plate_shots_only_with_one_room_plate():
    head = "Every shot is in the same room as <Picture 5>; the camera only looks."
    line = "<Picture 5> (background of [Shot 1], [Shot 2]): fully_preserved - the same walls."
    assert fit._plate_shots(line + "\n" + head) == "<Picture 5>: fully_preserved - the same walls.\n" + head
    other = "<Picture 6> (background of [Shot 2]): fully_preserved - the same walls."
    assert fit._plate_shots(other + "\n" + head) == other + "\n" + head
    assert fit._plate_shots(line) == line


def test_speaks_line_to_only_beside_the_dialogue_tag():
    tagged = ("[Shot 1] A wide shot. Ashi speaks her line to Du Tuiguan. While Ashi speaks, she nods. "
              "<Subject 1> (S1), eyes on Judge Du, not the lens, says, <d>[Chinese] 好</d>")
    assert "speaks her line" not in fit._speaks_line_to(tagged)
    assert "A wide shot. While Ashi speaks" in fit._speaks_line_to(tagged)
    silent = "[Shot 2] A wide shot. Ashi speaks her line to Du Tuiguan. She waits."
    assert fit._speaks_line_to(silent) == silent
    acted = tagged.replace("Ashi speaks her line to Du Tuiguan.", "Judge Du speaks to Ashi as he lays the brush down.")
    assert fit._speaks_line_to(acted) == acted


def test_held_place_only_for_the_prop_the_hands_sentence_names():
    text = ("Props: the half of a dark ebony tally, worn shiny -- at Matron Liu's right hand; the ledger -- on the desk; "
            "the brush, ink at the tip -- at Judge Du's left hand. At the first frame Matron Liu holds the Half of a "
            "dark ebony tally in the right hand, the left hand empty; Judge Du holds the brush in the right hand, the "
            "left hand empty; nobody holds anything else.")
    out = fit._held_place(text)
    assert "worn shiny; the ledger -- on the desk;" in out
    assert "-- at Judge Du's left hand." in out  # the hands sentence says the right hand: not a restatement
    assert fit._held_place(text.replace("At the first frame", "At first")) == text.replace("At the first frame",
                                                                                           "At first")


def test_only_speaker_only_with_a_listener_sentence():
    two = ("[Shot 4] A two-shot. Only Ashi speaks. <Subject 1> (S1), says, <d>x</d> Matron Liu only listens: "
           "Matron Liu's lips stay closed; Matron Liu does not speak.")
    assert "Only Ashi speaks." not in fit._only_speaks(two)
    solo = "[Shot 4] A two-shot. Only Ashi speaks. <Subject 1> (S1), says, <d>x</d>"
    assert fit._only_speaks(solo) == solo
