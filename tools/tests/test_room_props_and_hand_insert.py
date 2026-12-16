"""ROAN "Everyday finds" E02 start frames (2026-12-16): a hand insert drawn as another person's portrait, and a review
that failed frames for the coat and the jug their own prompt asked for."""
from __future__ import annotations

import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
for _p in (ROOT / "lines/nalu/runtime/tools", ROOT / "tools", ROOT):
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))

import nalu_qa_common as qa  # noqa: E402
import screenplay_compile as spc  # noqa: E402


@pytest.mark.parametrize("text,tags,owner", [
    ("Len's hand turns the envelope half round in front of Lead.", ["插入"], "LEN"),
    ("Len's right thumb pushes under the flap.", ["插入"], "LEN"),
    ("老陈的手把信转了半圈，推到小满面前。", ["插入"], "CHEN"),
    ("老陈右手按住信封。", ["插入"], "CHEN"),
    ("Len's hand turns the envelope.", [], ""),                       # no insert: the person is the picture
    ("Len turns the envelope over.", ["插入"], ""),
    ("The envelope lies in Len's hand.", ["插入"], "")])
def test_a_hand_insert_is_the_hand(text, tags, owner):
    cast = spc.Cast([{"id": "LEN", "name": "Len"}, {"id": "LEAD", "name": "the lead", "short_names": ["Lead"]},
                     {"id": "CHEN", "name": "老陈"}, {"id": "MAN", "name": "小满"}])
    assert spc.hand_insert_owner({"tags": tags, "actions": [{"text": text}]}, cast) == owner


def test_the_reviewer_is_told_what_stands_in_the_room():
    exp = object.__new__(qa.Expectations)
    start = {"props": {"P-COAT": {"place": "椅背上"}, "P-JUG": {"place": "桌上"}}}
    exp.contract = {"shots": [{"shot_id": "S1", "prompt_spec": {"continuity": {"state": {"start": start}}}}, {"shot_id": "S2"}],
                    "screenplay_v1": {"props": [{"id": "P-COAT", "name": "raincoat"}]}}
    assert exp.room_props({}, "S1") == {"room_props": ["P-JUG", "raincoat"]}
    assert exp.room_props({}, "S2") == {}


def test_a_hand_frame_is_not_framed_as_a_portrait():
    import camera_grammar_policy as cgp
    hand = [{"character_id": "LEN", "face_visibility": "HANDS_ONLY_FACE_OUT_OF_FRAME"}]
    rule = cgp.fixed_element_rule("CLOSE_UP", people=cgp.framed_people(hand))
    assert "头肩" not in rule["picture_range_zh"] and "只露出手和小臂" in rule["picture_range_zh"]
    assert cgp.framed_people([]) is False
    assert cgp.framed_people([*hand, {"character_id": "LEAD", "face_visibility": "FRONT_FACE_VISIBLE"}]) is True
    assert "头肩" in cgp.fixed_element_rule("CLOSE_UP")["picture_range_zh"]


def test_the_hand_acts_on_the_thing_not_on_the_person_named(tmp_path):
    """E02-S01-07: "... in front of Lead" made Lead the target of a frame she is not in (ACTION_TARGET_NOT_IN_CAST)."""
    import shutil
    src = ROOT / "tools/tests/fixtures/screenplay_e25"
    shutil.copytree(src, tmp_path / "s")
    play = tmp_path / "s" / "E25_SCREENPLAY.md"
    text = play.read_text(encoding="utf-8")
    names = [r["canonical_name"] for r in spc.compile_files(src, "E25")["contract"]["character_entities"]][:2]
    head, sep, rest = text.partition("\n## S02")
    play.write_text(head + f"\n\n（无声）{names[0]}的手把桌上的茶杯推到{names[1]}面前。 #插入\n" + sep + rest, encoding="utf-8")
    shots = spc.compile_files(tmp_path / "s", "E25", en_fallback=True)["contract"]["shots"]
    hit = [s for s in shots if "茶杯推到" in str(s["prompt_spec"]["action"].get("primary_action"))]
    assert len(hit) == 1
    spec = hit[0]["prompt_spec"]
    assert [c["face_visibility"] for c in spec["cast"]] == ["HANDS_ONLY_FACE_OUT_OF_FRAME"]
    assert spec["action"]["target_entity_id"] == spec["action"]["subject_id"] == spec["cast"][0]["character_id"]


def test_the_furniture_is_named_in_words():
    import build_keyframe_manifest as bkm
    spec = {"space": {"location_name": "one long rectangular table"}}
    assert "one long rectangular table" in bkm.room_furniture_line(spec, [{"role": "scene"}])
    assert bkm.room_furniture_line(spec, [{"role": "character"}]) == "" == bkm.room_furniture_line({}, [{"role": "scene"}])
