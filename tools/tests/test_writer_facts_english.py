"""What the six-section writer is told about a unit of an English series (ROAN "Everyday finds" E02, 2026-12-16)."""
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
for _p in (ROOT / "tools", ROOT, ROOT / "lines/nalu/runtime/tools"):
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))

from tools import h3_six_section as six  # noqa: E402

NAMES = {"LEN": "Len", "JO": "Jo"}


def shot(props, cast=("LEN",), framing="Len在Birch Lane kitchenclosed front room door旁"):
    return six._shot_facts({"cast": [{"character_id": c, "face_visibility": "FRONT_FACE_VISIBLE"} for c in cast],
                            "camera_plan": {"start_framing": framing, "end_framing": framing},
                            "continuity": {"props": props}}, {}, NAMES)


def test_half_chinese_framing_is_not_passed_on():
    assert not shot([])["framing"]["opens_as"]
    assert shot([], framing="Len at the table")["framing"]["opens_as"] == "Len at the table"


def test_only_moves_seen_in_the_frame():
    plates = {"name_en": "plates", "start": {"place_en": "on the table"}, "end": {"holder": "JO", "hand": "left"}}
    fork = {"name_en": "fork", "start": {"holder": "JO", "hand": "right"}, "end": {"place_en": "on the plates"}}
    letter = {"name_en": "letter", "start": {"holder": "JO"}, "end": {"holder": "LEN", "hand": "left"}}
    down = {"name_en": "cup", "start": {"holder": "LEN", "hand": "left"}, "end": {"place_en": "on the table"}}
    assert [m["prop"] for m in shot([plates, fork, letter, down])["props_that_move"]] == ["letter", "cup"]
    assert [m["prop"] for m in shot([plates, fork], cast=("JO",))["props_that_move"]] == ["plates", "fork"]


def test_looks_and_outfit_come_from_an_english_contract():
    assert six._own_look({"appearance_ch1": "short sandy hair", "wardrobe_garments": {
        "outer_layer": "blue work shirt;", "footwear": "boots"}}) == ("short sandy hair", "blue work shirt; boots")
    assert six._own_look({"appearance_ch1": "短发", "wardrobe_garments": {"outer_layer": "蓝衬衫"}}) == ("", "")


def test_a_later_shot_says_where_a_person_stands_who_is_not_in_the_opening():
    from tools import h3_six_section as six
    def spec(cid, where):
        return {"cast": [{"character_id": cid, "face_visibility": "FRONT_FACE_VISIBLE"}],
                "continuity": {"people": {cid: {"where_en": where}}}}
    names = {"CHAR-JO": "Jo", "CHAR-LEN": "Len", "CHAR-LEAD": "the lead"}
    jo = spec("CHAR-JO", "standing at the pale worktop by the sink")
    len_ = spec("CHAR-LEN", "standing at the corner of the table, close in front of Lead")
    assert six._positions(len_, [jo], names, {"lead"}) == ["Len is standing at the corner of the table"]
    assert six._positions(len_, [jo, len_], names, {"lead"}) == []          # said already
    assert six._positions(spec("CHAR-LEN", ""), [jo], names, set()) == []


def test_a_reference_pitch_that_does_not_confirm_the_sex_judges_nobody():
    import sys
    from pathlib import Path
    sys.path.append(str(Path(__file__).resolve().parents[2] / "lines/nalu/runtime/tools"))
    import scene_chunk_qa as qa
    from tools import h3_scene_chunk as hc
    cast = {"characters": {"CHAR-LEAD": {"gender": "female", "reference_f0_hz": 289.65},
                           "CHAR-LEN": {"gender": "male", "reference_f0_hz": 203.11},
                           "CHAR-MAX": {"gender": "male", "reference_f0_hz": 110.0}}}
    anchors = qa.voice_anchors(cast)
    assert set(anchors) == {"CHAR-LEAD", "CHAR-MAX"}
    assert hc.voice_owner_verdict(215.7, "CHAR-LEAD", {"CHAR-LEAD": anchors["CHAR-LEAD"]})[1] == "OK"
    assert hc.voice_owner_verdict(120.0, "CHAR-LEAD", anchors)[1] == "WRONG"   # a real man's voice is still found
