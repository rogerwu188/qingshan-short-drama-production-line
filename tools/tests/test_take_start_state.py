"""Everybody in a start frame has a place, the map agrees with the writer's sides, an English line knows who it is said to
(ROAN "Everyday finds" E03, 2026-12-17)."""
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
for _p in (ROOT, ROOT / "tools", ROOT / "lines/nalu/runtime/tools"):
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))

import character_distinctness as cd  # noqa: E402
import director_pass as dp  # noqa: E402
import screenplay_compile as sc  # noqa: E402
from tools import steady_take as take  # noqa: E402


class Cast:
    rows = {"CHAR-MIRI": "Miri", "CHAR-LEAD": "Lead", "CHAR-JO": "Jo"}

    def resolve(self, text):
        return next((c for c, n in self.rows.items() if n.lower() == text.strip().lower()), "")

    def prefix(self, text):
        return next(((c, "") for c, n in self.rows.items() if text.strip().lower().startswith(n.lower())), None)

    def mentions(self, text):
        return [c for c, n in self.rows.items() if n in text]


def test_english_addressee():
    cast = Cast()
    assert sc._addressee("to Miri, across the whole room, not letting it go", cast) == "CHAR-MIRI"
    assert sc._addressee("OS，from the kitchen door, to Miri", cast) == "CHAR-MIRI"
    assert sc._addressee("to Lead, working it out, then turning her head toward Miri", cast) == "CHAR-LEAD"
    assert sc._addressee("beside Lead, half to himself", cast) == ""
    assert sc._addressee("对Miri", cast) == "CHAR-MIRI"


def test_standing_beside_somebody_is_not_touching_him():
    cast, named = Cast(), ["CHAR-LEAD", "CHAR-JO", "CHAR-MIRI"]
    assert sc._touch_named(["Lead comes half a step out from beside Jo, toward Miri."], named, cast) in ([], ["CHAR-LEAD"])
    assert "CHAR-JO" in sc._touch_named(["Lead grabs Jo by the wrist."], named, cast)
    assert sc._touch_named(["阿拾推开Jo"], named, cast) == named


def test_map_slots_follow_the_sides():
    shot = {"continuity": {"sides": {"A": "left", "B": "middle", "C": "right"}}}
    assert take.map_slots(shot, ["C", "B", "A"], "north") == [2, 1, 0]
    assert take.map_slots(shot, ["C", "B", "A"], "south") == [0, 1, 2]
    assert take.map_slots(shot, ["C", "A"], "north") == [1, 0]
    assert take.map_slots(shot, ["C", "B", "A"], "east") == take.map_slots({}, ["C", "B", "A"], "north") == [0, 1, 2]


def test_a_person_added_to_the_picture_gets_his_place_and_what_he_holds():
    where = {"where": "standing by the door", "where_en": "standing by the door", "posture": "standing"}
    shot = {"shot_id": "S1", "prompt_spec": {
        "cast": [{"character_id": "CHAR-MIRI", "face_visibility": "FRONT_FACE_VISIBLE"},
                 {"character_id": "CHAR-JO", "face_visibility": "THREE_QUARTER_BUST"}],
        "continuity": {"present": {"CHAR-JO": where}, "people": {},
                       "props": [{"name": "letter", "look_zh": "bare paper sheet", "name_en": "cream letter", "start": {"holder": "CHAR-JO", "hand": "left"}}],
                       "state": {"start": {"people": {"CHAR-MIRI": {"where": "x"}}}, "start_zh": ["Miri x", "door开着"],
                                 "start_en": ["Miri is x", "the door is open"]}}}}
    contract = {"character_entities": [{"character_id": "CHAR-JO", "canonical_name": "Jo", "english_name": "Jo"}]}
    applied: list[str] = []
    dp._apply_positions(contract, [shot], applied)
    state = shot["prompt_spec"]["continuity"]["state"]
    assert state["start_zh"] == ["Miri x", "Jo standing by the door，不看镜头", "door开着", "letter（bare paper sheet）在Jo左手里"]
    assert state["start_en"][1].startswith("Jo is standing by the door") and "Jo's left hand holds the cream letter" in state["start_en"]
    dp._apply_positions(contract, [shot], applied)
    assert applied == ["POSITION:S1:CHAR-JO"] and len(state["start_zh"]) == 4


def test_a_redrawn_character_loses_the_old_turnaround_sheet(tmp_path):
    for name in ("E03_CHAR-MIRI_tsk_abcdefgh1.png", "E03_CHAR-MIRI__MULTIVIEW_REFERENCE_SHEET_tsk_abcdefgh2.png",
                 "E03_CHAR-JO_tsk_abcdefgh3.png"):
        (tmp_path / name).write_bytes(b"x")
    assert len(cd.park_subject_plates(tmp_path, "E03", "CHAR-MIRI")) == 2
    assert [p.name for p in tmp_path.glob("*.png")] == ["E03_CHAR-JO_tsk_abcdefgh3.png"]


def test_a_prop_nobody_can_see_is_not_asked_for():
    props = [{"prop": "dishcloth", "owner_id": "LEN"}, {"prop": "linen", "owner_id": "MIRI"}, {"prop": "letter", "owner_id": "JO"}]
    ledger = [{"name": "dishcloth", "start": {"holder": "LEN"}, "end": {"holder": "LEN"}},
              {"name": "letter", "start": {"place": "envelope里", "place_en": "inside the blue envelope"}, "end": {"holder": "JO"}}]
    spec = {"cast": [{"character_id": "JO", "face_visibility": "FRONT_FACE_VISIBLE"}], "props": props,
            "continuity": {"props": ledger, "present": {"JO": {}, "LEN": {}}}}
    assert take.props_out_of_frame({"prompt_spec": spec}) == {"dishcloth", "linen", "letter"}
    assert take.props_out_of_frame(spec, whole_shot=True) == {"dishcloth", "linen"}   # the letter comes out in the clip
    assert take.props_out_of_frame({**spec, "beat_role": "INSERT"}) == set()
    assert take.props_out_of_frame({k: v for k, v in spec.items() if k != "continuity"}) == set()
