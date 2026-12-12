"""SET_STATE_FROM_ACTION_V1 (焚骨宴 E10 attempt 2, S5 block E10_CODE_BLOCKER_20261212_DOOR_STATE) on the real E10 script.

秋雁 closes and bolts the courtyard gate in E10-S01-07 (做=她笑着关门 | 出=门板合拢，木闩正被她往里推 | 收=闩落死) but the
STATE_LEDGER kept 门=open at START and END, holds_en said "the gate stays open for the whole clip" and the H3 chunk
said "In every shot the door stays open" next to "she closes the door".
"""
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
for p in (ROOT / "lines" / "nalu" / "runtime" / "tools", ROOT / "tools", ROOT):
    if str(p) not in sys.path:
        sys.path.insert(0, str(p))

import continuity_plan as cp  # noqa: E402
import screenplay_compile as sc  # noqa: E402

FX = ROOT / "tools" / "tests" / "fixtures" / "noncombat_e10"


def test_set_change_reads_authored_actions():
    assert cp.set_change(["她收好针线，右手正移向门板", "她笑着关门", "门板合拢，木闩正被她往里推", "闩落死"], "门") == "closed"
    assert cp.set_change(["Crusher 用左肩撞开会议室的门"], "门") == "open"
    assert cp.set_change(["推门出去，门半掩着"], "门") == "half open"
    assert cp.set_change(["阿拾起身把门拉开一半"], "门") == "half open"
    assert cp.set_change(["她推门进来，反手把门关上"], "门") == "closed"   # the last change wins
    assert cp.set_change(["他把窗推开"], "窗") == "open"
    assert cp.set_change(["阿拾把柜门合上"], "门") == ""                 # a cabinet door is not the room's door
    assert cp.set_change(["阿拾把柜门合上"], "柜门") == "closed"
    assert cp.set_change(["她看着合死的门"], "门") == ""                  # looking at a shut door changes nothing
    assert cp.set_change(["她端着茶托转身出门，把门带死"], "门") == "closed"   # E10-S03-06
    assert cp.set_change(["她一手托着茶托跨过门槛，一手把门带上一半"], "门") == "half open"  # E10-S03-01


def _compile():
    return sc.compile_screenplay(sc.parse((FX / "E10_SCREENPLAY.md").read_text(encoding="utf-8")),
                                 sc.read_light_yaml((FX / "E10_CAST_PROPS.yaml").read_text(encoding="utf-8")), {}, {},
                                 episode="E10", en_fallback=True)


def test_e10_gate_closes_in_s01_07_and_stays_closed():
    shots = {s["shot_id"]: s for s in _compile()["contract"]["shots"]}
    state = lambda sid: shots[sid]["prompt_spec"]["continuity"]["state"]  # noqa: E731
    s07 = state("E10-S01-07")
    assert s07["start"]["set"]["门"] == "open" and s07["end"]["set"]["门"] == "closed"
    assert not any("stays" in h and "door" in h.lower() or "stays open" in h for h in s07.get("holds_en") or [])
    s08 = state("E10-S01-08")
    assert s08["start"]["set"]["门"] == "closed" == s08["end"]["set"]["门"]
    assert all("open" not in h for h in s08.get("holds_en") or [])


def test_set_description_narrating_its_state():
    """E10-S03 @站位 门=屋内木门·被从外面推开一半 read "pushed halfway open from outside stays closed"."""
    assert cp.split_set({"门": "屋内木门·被从外面推开一半"})[1] == {"门": "half open"}
    assert cp.split_set({"门": "屋内木门·从里面插着闩"})[1] == {"门": "closed"}
    assert cp.split_set({"门": "矮墙院院门·从外面被推开"})[1] == {"门": "closed"}  # the shot plays the opening
    assert cp.split_set({"门": "石阶顶上的木门·关"})[1] == {"门": "closed"}
    shots = {s["shot_id"]: s for s in _compile()["contract"]["shots"]}
    assert shots["E10-S03-01"]["prompt_spec"]["continuity"]["state"]["start"]["set"]["门"] == "half open"


def test_s2_refreshes_a_frozen_in_flight_contract():
    """E10 attempt 2 had S3 / S4 PASS, so S1 never recompiled its contract: S2 refreshes the frozen ledger."""
    import json  # noqa: PLC0415
    contract = json.loads((FX / "E10_CONTRACT_SET_LEDGER_FROZEN.json").read_text(encoding="utf-8"))
    changed = cp.refresh_set_states(contract["shots"])
    assert "E10-S01-07" in changed and "E10-S03-06" in changed
    state = {s["shot_id"]: s["prompt_spec"]["continuity"]["state"] for s in contract["shots"]}
    assert state["E10-S01-07"]["start"]["set"] == {"门": "open"} and state["E10-S01-07"]["end"]["set"] == {"门": "closed"}
    assert state["E10-S01-07"]["holds_en"] == []
    assert state["E10-S01-08"]["holds_en"] == ["the low-walled courtyard gate stays closed for the whole clip"]
    assert "the low-walled courtyard gate is closed -- shut, nobody in it" in state["E10-S01-08"]["start_en"]
    assert state["E10-S03-01"]["start"]["set"] == {"门": "half open"}
    assert state["E10-S03-06"]["end"]["set"] == {"门": "closed"}
    assert cp.refresh_set_states(contract["shots"]) == []  # idempotent


def test_set_noun_never_narrates_a_state():
    assert cp.set_noun_en("the low-walled courtyard gate, being pushed open from outside") == "the low-walled courtyard gate"
    assert cp.set_noun_en("wooden door inside the room, with its bolt fastened from the inside") == "wooden door inside the room"
    assert cp.set_noun_en("the door") == "the door"
