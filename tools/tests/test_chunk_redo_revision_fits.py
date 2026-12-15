"""REDO_REVISION_FITS_V1 + WARDROBE_BIBLE_IN_PROMPT_V1 (焚骨宴 E10 attempt 2, S6 block 2026-12-12) on real E10 data.

* VU-001's SCENE_CHUNK prompt was 9 998 runes; the review's three corrections did not fit, the revision was SKIPPED and
  the paid redo went out as the same request.  Now the engine's generic redo sentences give way, more restated
  boilerplate is trimmed, the corrections are kept, and a paid redo carrying none of them is stopped free.
* VU-006/007 failed wardrobe_matches_bible (阿拾's 素色软衣, 秋雁's 浅青汗巾): the bible's structured garments never
  reached the prompt.
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
for p in (ROOT, ROOT / "tools", ROOT / "lines" / "nalu" / "runtime" / "tools"):
    if str(p) not in sys.path:
        sys.path.insert(0, str(p))

from tools import h3_prompt_fit as fit  # noqa: E402
from tools import h3_provider_prompt_renderer as r  # noqa: E402
from tools import submit_giggle_video_manifest_v2 as submit  # noqa: E402
from tools.wardrobe_identity_contract import bible_wardrobe_text  # noqa: E402

FX = ROOT / "tools" / "tests" / "fixtures" / "noncombat_e10"


def _vu001():
    text = (FX / "E10-VU-001_prompt_before_redo.txt").read_text(encoding="utf-8")
    row = json.loads((FX / "E10-VU-001_redo_revision.json").read_text(encoding="utf-8"))
    return text, {"h3_redo_revision": row["h3_redo_revision"], "h3_redo_findings": row["h3_redo_findings"]}


#: the restatement trims added after E13's S6 blocks (SPEAKER_EYELINE_REPEAT_V1, ADDITION_RESERVE_V1)
_LATER_TRIMS = {"SPEAKER_EYELINE_REPEAT", "SUMMARY_VOICES_REPEAT", "PLATE_SHOTS_REPEAT", "SPEAKS_LINE_TO_REPEAT",
                "HELD_PROP_PLACE_REPEAT", "ONLY_SPEAKER_REPEAT"}


def _trims_before_e13(mp):
    """The trim set before SPEAKER_EYELINE_REPEAT_V1 / ADDITION_RESERVE_V1, so the tight-space safety-net paths stay
    covered."""
    mp.setattr(fit, "TRIMS", tuple(t for t in fit.TRIMS if t[0] not in _LATER_TRIMS))


def test_vu001_redo_keeps_every_correction_within_the_rune_limit(monkeypatch):
    _trims_before_e13(monkeypatch)
    text, unit = _vu001()
    assert len(text) == 9998
    out, receipt = r._with_redo_revision(unit, {"unit_id": "E10-VU-001"}, text, {})
    note = receipt["h3_redo_revision"]
    assert note.get("status") != "SKIPPED" and note.get("kept") == 3
    final, _trims = fit.fit_to_limit(out)
    assert len(final) <= fit.PROVIDER_RUNE_LIMIT
    assert all(s in final for s in unit["h3_redo_revision"]["sentences"])
    # the generic redo sentences gave way to the review's own corrections
    assert "The previous take skipped planned actions" not in final
    for token in fit.protected_tokens(text):
        assert token in final


def test_new_trims_only_touch_restatements():
    text, _unit = _vu001()
    trimmed = fit._prop_holder_where(text)
    assert "-- at Qiu Yan's left hand;" in trimmed and "-- at Qiu Yan's left hand, standing" not in trimmed
    assert fit._shot1_start_repeat("<Picture 1> is the first frame of [Shot 1]: Ann is Standing by the door, eyes on Bo.\n"
                                   "[Shot 1] The shot begins. Ann is Standing by the door. Ann opens it.") == \
        ("<Picture 1> is the first frame of [Shot 1]: Ann is Standing by the door, eyes on Bo.\n"
         "[Shot 1] The shot begins. Ann opens it.")
    short = "within the limit"
    assert fit.fit_to_limit(short) == (short, [])


def test_paid_redo_without_any_correction_is_stopped_free():
    text, unit = _vu001()
    task = {"task_key": "E10-VU-001", **unit}
    assert submit.redo_revision_missing(task, text) == unit["h3_redo_revision"]["sentences"]
    out, _ = r._with_redo_revision(unit, {"unit_id": "E10-VU-001"}, text, {})
    assert submit.redo_revision_missing(task, out) is None
    assert submit.redo_revision_missing({"task_key": "x"}, text) is None


def test_bible_garments_reach_the_prompt_wardrobe():
    qiuyan = {"authored_description": "藕荷色细布袄裙，外罩一件浅青半臂，怀里常抱针线篓",
              "outer_layer": "藕荷色粗布袄裙，腰上系一条浅青汗巾，怀里别着一枚缠线的银针", "inner_layer": "剧本未指定"}
    ashi = {"authored_description": "洗得发白的灰蓝粗布短袄，袖口卷到小臂，腰间一条麻绳",
            "outer_layer": "洗得发白的灰蓝粗布短袄，袖口卷到小臂，腰间一条麻绳，今夜外罩一件半旧的素色软衣",
            "belt_or_fastening": "腰间麻绳"}
    assert "浅青汗巾" in bible_wardrobe_text(qiuyan) and bible_wardrobe_text(qiuyan).startswith("藕荷色细布袄裙")
    assert bible_wardrobe_text(ashi).endswith("今夜外罩一件半旧的素色软衣")
    assert bible_wardrobe_text({"authored_description": "一身黑袍", "outer_layer": "剧本未指定"}) == "一身黑袍"


def test_vu001_final_fix_sentence_always_reaches_the_prompt():
    """The final fix round (BURNED_TEXT + SKIN_SHEEN) on VU-001's 9 972-rune prompt: its sentence was SKIPPED and the
    paid final-fix take would have gone out without it.  The earlier review corrections give way last-first."""
    import pytest

    row = json.loads((FX / "E10-VU-001_final_fix.json").read_text(encoding="utf-8"))
    text = (FX / "E10-VU-001_prompt_after_redo.txt").read_text(encoding="utf-8")
    unit = {k: row[k] for k in ("h3_redo_revision", "h3_redo_findings", "h3_final_fix")}
    with pytest.MonkeyPatch.context() as mp:  # the safety net: the trims E10 had, no reserve
        _trims_before_e13(mp)
        out, receipt = r._with_final_fix(unit, {"unit_id": "E10-VU-001"}, text, {})
    assert receipt["h3_final_fix"]["sentence"] != "SKIPPED"
    assert row["h3_final_fix"]["sentence"] in out and len(out) <= fit.PROVIDER_RUNE_LIMIT
    assert receipt["h3_final_fix"]["made_room"]
    assert sum(s in out for s in row["h3_redo_revision"]["sentences"]) >= 1
    for token in fit.protected_tokens(text):
        assert token in out
    task = {"task_key": "E10-VU-001", **unit}
    assert submit.final_fix_missing(task, text) and not submit.final_fix_missing(task, out)
    assert not submit.final_fix_missing({"task_key": "x"}, text)


def test_every_addition_is_checked_before_the_post():
    row = json.loads((FX / "E10-VU-001_final_fix.json").read_text(encoding="utf-8"))
    text = (FX / "E10-VU-001_prompt_after_redo.txt").read_text(encoding="utf-8")
    task = {"task_key": "E10-VU-001", **{k: row[k] for k in ("h3_redo_revision", "h3_final_fix")}, "h3_burn_retry": 1}
    assert submit.additions_missing(task, text) == ["FINAL_FIX", "BURN_RETRY"]
    unit = dict(task)
    out, receipt = r._with_burn_retry(unit, {"unit_id": "E10-VU-001"}, text, {})
    assert receipt["h3_burn_retry"]["sentence"] != "SKIPPED" and receipt["h3_final_fix"]["sentence"] != "SKIPPED"
    assert submit.additions_missing(task, out) == [] and len(out) <= fit.PROVIDER_RUNE_LIMIT


def _e13_vu005():
    text = (FX / "E13-VU-005_prompt_before_redo.txt").read_text(encoding="utf-8")
    row = json.loads((FX / "E13-VU-005_redo_revision.json").read_text(encoding="utf-8"))
    return text, {"h3_redo_revision": row["h3_redo_revision"]}


def test_e13_vu005_no_room_for_full_corrections_keeps_the_compact_form():
    """REDO_REVISION_COMPACT_V1 (焚骨宴 E13 S6, 2026-12-15): a 10 749-rune SCENE_CHUNK trims to 9 924, leaving no room
    for either line-QA correction; the revision was SKIPPED and the submitter stopped S6.  Their short forms fit."""
    from tools import redo_prompt_revision as rev

    import pytest

    text, unit = _e13_vu005()
    assert len(text) == 10749
    # with SPEAKER_EYELINE_REPEAT_V1 the full corrections fit; the compact path is checked on the trims E13 had
    with pytest.MonkeyPatch.context() as mp:
        _trims_before_e13(mp)
        out, receipt = r._with_redo_revision(unit, {"unit_id": "E13-VU-005"}, text, {})
        final, _trims = fit.fit_to_limit(out)
    note = receipt["h3_redo_revision"]
    assert note.get("status") != "SKIPPED" and note.get("mode") == "FIT_COMPACT" and note.get("kept") >= 1
    assert len(final) <= fit.PROVIDER_RUNE_LIMIT
    assert rev.COMPACT_EN["LINE_MISSING"] in final and rev.HEAD_COMPACT_EN in final
    for token in fit.protected_tokens(text):
        assert token in final
    task = {"task_key": "E13-VU-005", **unit}
    assert submit.redo_revision_missing(task, text) == unit["h3_redo_revision"]["sentences"]
    assert submit.redo_revision_missing(task, final) is None
    assert submit.additions_missing(task, final) == []


def test_compact_forms_are_short_and_cover_the_line_qa_findings():
    from tools import redo_prompt_revision as rev

    assert set(rev.COMPACT_EN) == set(rev.LINE_QA_RULES_EN)
    assert all(len(s) < 60 for s in rev.COMPACT_EN.values())
    assert rev.compact_sentences(["LINE_MISSING:S02-09", "LINE_MISSING", "UNKNOWN"]) == [rev.COMPACT_EN["LINE_MISSING"]]


def test_a_full_correction_that_fits_is_never_replaced_by_the_compact_form():
    text, unit = _vu001()
    out, receipt = r._with_redo_revision(unit, {"unit_id": "E10-VU-001"}, text, {})
    assert receipt["h3_redo_revision"].get("mode") != "FIT_COMPACT"


def test_e13_vu006_speaker_eyeline_restatement_makes_room():
    """SPEAKER_EYELINE_REPEAT_V1 (焚骨宴 E13 S6, 2026-12-15): a three-speaker SCENE_CHUNK (10 791 runes) was still 10 035
    after every earlier trim and the compile stopped S6.  A speaker's "X's eyes stay on Y, never on the lens." repeats
    the same shot's dialogue tag "eyes on Y, not the lens"; dropping only that pair fits it."""
    text = (FX / "E13-VU-006_prompt_before_fit.txt").read_text(encoding="utf-8")
    assert len(text) == 10791
    out, trims = fit.fit_to_limit(text)
    assert len(out) <= fit.PROVIDER_RUNE_LIMIT and trims[-1] == "SPEAKER_EYELINE_REPEAT"
    assert fit.protected_tokens(text) <= fit.protected_tokens(out)
    # listeners keep their eyeline; every speaker tag keeps its own
    assert "Matron Liu's eyes stay on Ashi, never on the lens." in out
    assert out.count("eyes on Matron Liu, not the lens") == text.count("eyes on Matron Liu, not the lens")


def test_speaker_eyeline_trim_only_touches_the_matching_pair():
    text = ("<Subject 1> is Ann, whose face come from <Picture 1>.\n<Subject 2> is Bo, whose face come from <Picture 2>.\n"
            "[Shot 1] Ann's eyes stay on Bo, never on the lens. Bo's eyes stay on Ann, never on the lens. "
            "<Subject 1> (S1), eyes on Bo, not the lens, says, <d>Hi</d>\n"
            "[Shot 2] Ann's eyes stay on the door, never on the lens. <Subject 1> (S1), eyes on Bo, not the lens, says, "
            "<d>Go</d>")
    out = fit._speaker_eyeline_repeat(text)
    assert "[Shot 1] Bo's eyes stay on Ann, never on the lens. <Subject 1>" in out
    assert "Ann's eyes stay on the door, never on the lens." in out
    assert out.count("Ann's eyes stay on Bo") == 0


def test_e13_vu005_full_corrections_fit_once_speaker_eyelines_are_trimmed():
    text, unit = _e13_vu005()
    out, receipt = r._with_redo_revision(unit, {"unit_id": "E13-VU-005"}, text, {})
    final, _trims = fit.fit_to_limit(out)
    assert len(final) <= fit.PROVIDER_RUNE_LIMIT
    assert all(s in final for s in unit["h3_redo_revision"]["sentences"])


def test_e13_vu006_burn_retry_and_line_correction_both_reach_the_prompt():
    """焚骨宴 E13 S6 (2026-12-15, after #627): VU-006's burned-caption retry (10 562 runes before it) had no room for its
    clean-picture sentence on the regular trims, so the retry sentence was SKIPPED and the submitter stopped S6
    (REDO_REVISION_NOT_IN_PROMPT:BURN_RETRY).  With the speaker eyeline restatements trimmed both additions fit."""
    from tools import h3_burn_retry as br

    text = (FX / "E13-VU-006_prompt_before_burn_retry.txt").read_text(encoding="utf-8")
    assert len(text) == 10562
    unit = {"h3_burn_retry": 1,
            "h3_redo_revision": {"findings": ["LINE_MISSING"], "sentences": [
                "Every written line is spoken in full and in its written order; no line is skipped or cut short."]}}
    out, receipt = r._with_burn_retry(unit, {"unit_id": "E13-VU-006"}, text, {})
    assert receipt["h3_burn_retry"]["sentence"] != "SKIPPED"
    assert br.retry_sentence(1, False, False) in out and len(out) <= fit.PROVIDER_RUNE_LIMIT
    assert submit.additions_missing({"task_key": "E13-VU-006", **unit}, out) == []
    for token in fit.protected_tokens(text):
        assert token in out


def test_e13_vu005_final_fix_keeps_the_earlier_corrections_in_short_form():
    """焚骨宴 E13 S6 final-fix round (2026-12-15): VU-005's final-fix sentence made room by dropping both earlier
    line-QA corrections whole; the submitter then refused the take (REDO_REVISION_NOT_IN_PROMPT).  The corrections now
    shrink to their short forms first, and a final-fix take that carries its own sentence is bound by it."""
    from tools import h3_burn_retry as br
    from tools import redo_prompt_revision as rev

    text = (FX / "E13-VU-005_before_final_fix.txt").read_text(encoding="utf-8")
    row = json.loads((FX / "E13-VU-005_final_fix.json").read_text(encoding="utf-8"))
    unit = {k: row[k] for k in ("h3_burn_retry", "h3_redo_revision", "h3_final_fix")}
    out, receipt = r._with_burn_retry(unit, {"unit_id": "E13-VU-005"}, text, {})
    assert receipt["h3_final_fix"]["sentence"] == row["h3_final_fix"]["sentence"]
    assert row["h3_final_fix"]["sentence"] in out and br.retry_sentence(1, False, False) in out
    assert len(out) <= fit.PROVIDER_RUNE_LIMIT
    assert sum(s in out for s in rev.compact_sentences(row["h3_redo_revision"]["findings"])) >= 1 or \
        sum(s in out for s in row["h3_redo_revision"]["sentences"]) >= 1
    assert submit.additions_missing({"task_key": "E13-VU-005", **unit}, out) == []
    for token in fit.protected_tokens(text):
        assert token in out


def test_a_final_fix_take_is_bound_by_its_own_sentence():
    sentence = "Only the dialogue is heard."
    task = {"task_key": "x", "h3_final_fix": {"sentence": sentence},
            "h3_redo_revision": {"findings": ["LINE_MISSING"], "sentences": ["Every written line is spoken."]}}
    assert submit.redo_revision_missing(task, "prompt " + sentence) is None
    assert submit.redo_revision_missing(task, "prompt without either") == ["Every written line is spoken."]
