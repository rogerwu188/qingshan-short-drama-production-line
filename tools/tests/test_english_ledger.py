"""ROAN "Everyday finds" E02 (2026-12-16), an English series: the state every start frame is drawn from stood still --
Len "in the sunroom doorway" for 22 shots, the second envelope listed from shot 1, three doors read as one."""
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
for _p in (ROOT / "lines/nalu/runtime/tools", ROOT / "tools", ROOT):
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))

import build_keyframe_manifest as bkm  # noqa: E402
import continuity_plan as cp  # noqa: E402

NAMES = {"LEN": "Len", "LEAD": "Lead", "JO": "Jo"}
PROPS = {"P-CREAM": {"name": "cream envelope", "aliases": ["CreamEnvelope"], "owner": "LEN", "description_en": "One faded cream envelope"},
         "P-BLUE": {"name": "blue envelope", "aliases": ["BlueEnvelope"], "owner": "LEN", "description_en": "One blue envelope"},
         "P-PLATES": {"name": "plates", "owner": "JO", "description_en": "Three plates"},
         "P-FORK": {"name": "fork", "owner": "JO", "description_en": "Plain fork"}}


def walk(blocking, shots):
    ctx = cp.Ctx(resolve=lambda n: next((c for c, v in NAMES.items() if v == n), ""), name=lambda c: NAMES.get(c, c),
                 en_name=lambda c: NAMES.get(c, c), translate=lambda field, zh, where: zh, prop_rows=PROPS)
    pairs = []
    for i, (cast, action, flow) in enumerate(shots, 1):
        pairs.append(({"kind": "silent", "actions": [{"text": action}], "flow": cp.parse_flow(flow)},
                      {"shot_id": f"E-S01-{i:02d}", "entry_state": "", "completion_state": "",
                       "prompt_spec": {"cast": [{"character_id": c} for c in cast], "action": {"subject_id": cast[0]}}}))
    cp.apply_scene({"num": "S01", "blocking": cp.parse_blocking(blocking)}, pairs, ctx, scene_index=0)
    return [p[1]["prompt_spec"]["continuity"]["state"] for p in pairs]


BLOCKING = ("Lead=seated in the fourth chair | Jo=standing at the end of the table | Len=standing in the doorway | "
            "物=CreamEnvelope@Len.右手;BlueEnvelope@CreamEnvelope下;plates@桌上;fork@Jo.右手 | "
            "门=sunroom door·开;porch door·关")


def test_people_move_and_sit_and_stand():
    st = walk(BLOCKING, [
        (["LEN"], "Len walks to the table.", "入=Len is walking | 出=Len is slowing | 姿=Len=standing at the table, across from Lead"),
        (["LEN", "LEAD"], "Len lowers himself into the chair across from Lead.", "入=x | 出=y | 姿=Len=seated across the table from Lead"),
        (["LEN", "LEAD"], "Len rubs his thumb.", "入=x | 出=y"),
        (["LEAD", "LEN"], "Lead gets up from her chair.", "入=x | 出=y | 姿=Lead=standing at Len's side of the table"),
        (["LEN", "LEAD"], "Len looks up.", "入=x | 出=y"),
        (["LEN", "LEAD"], "Len waits.", "入=x | 出=y | 姿=Len=站")])
    where = [{c: (p["where"], p["posture"]) for c, p in s["start"]["people"].items()} for s in st]
    assert where[0]["LEN"] == ("standing in the doorway", "standing")
    assert where[1]["LEN"] == ("standing at the table, across from Lead", "standing")
    assert where[2]["LEN"] == ("seated across the table from Lead", "seated")
    assert where[3]["LEAD"] == ("seated in the fourth chair", "seated")
    assert where[4]["LEAD"] == ("standing at Len's side of the table", "standing")
    assert where[5]["LEN"] == ("standing across the table from Lead", "standing")


def test_first_shot_states_everybody_and_the_hidden_letter_stays_hidden():
    st = walk(BLOCKING, [(["LEN"], "Len walks in.", "入=x | 出=y"),
                         (["LEN"], "Len draws a second envelope.", "入=x | 出=y | 物=BlueEnvelope@Len.左手"),
                         (["LEAD", "JO"], "Lead looks up.", "入=x | 出=y")])
    assert set(st[0]["start"]["people"]) == {"LEN", "LEAD", "JO"} and set(st[1]["start"]["people"]) == {"LEN"}
    assert all("blue" not in " ".join(s["start_en"] + s["start_zh"]).lower() for s in st[:2])
    assert any("blue envelope ends in Len's left hand" in line for line in st[1]["end_changes_en"])
    assert "Len standing in the doorway" in st[0]["start_zh"][0]


def test_the_hidden_letter_is_in_no_reference_list_before_it_comes_out():
    ctx = cp.Ctx(resolve=lambda n: next((c for c, v in NAMES.items() if v == n), ""), name=lambda c: NAMES.get(c, c),
                 en_name=lambda c: NAMES.get(c, c), translate=lambda field, zh, where: zh, prop_rows=PROPS)
    shots = []
    for i, flow in enumerate(("入=x | 出=y", "入=x | 出=y | 物=BlueEnvelope@Len.左手"), 1):
        shots.append(({"kind": "silent", "actions": [{"text": "Len waits."}], "flow": cp.parse_flow(flow)},
                      {"shot_id": f"E-{i}", "entry_state": "", "completion_state": "", "prompt_spec": {
                          "cast": [{"character_id": "LEN"}], "action": {"subject_id": "LEN"},
                          "props": [{"prop": "blue envelope", "prop_id": "P-BLUE"}, {"prop": "plates", "prop_id": "P-PLATES"}]}}))
    cp.apply_scene({"num": "S01", "blocking": cp.parse_blocking(BLOCKING)}, shots, ctx, scene_index=0)
    assert [[r["prop_id"] for r in s[1]["prompt_spec"]["props"]] for s in shots] == [["P-PLATES"], ["P-BLUE", "P-PLATES"]]


def test_each_door_keeps_its_own_state():
    st = walk(BLOCKING, [(["LEN"], "Len walks in.", "入=x | 出=y")])
    assert st[0]["start"]["set"] == {"sunroom door": "open", "porch door": "closed"}
    assert cp.parse_blocking("门=当铺大门·半开")["set"] == {"门": "当铺大门·半开"}


def test_what_an_off_frame_person_holds_is_not_asked_for():
    st = walk(BLOCKING, [(["JO"], "Jo lifts the plates.", "入=x | 出=y | 物=plates@Jo.左手;fork@plates上"),
                         (["LEN", "LEAD"], "Len nods.", "入=x | 出=y"), (["JO"], "Jo walks.", "入=x | 出=y")])
    text = " ".join(st[1]["start_zh"] + st[1]["start_en"])
    assert "plates" not in text and "fork" not in text
    assert "fork在plates上" in st[2]["start_zh"] and not any("空着" in r for s in st for r in s["start_zh"] if "plates" in r)


def test_under_a_table_is_still_seen():
    ctx = cp.Ctx(resolve=lambda n: "", name=str, en_name=str, translate=lambda f, z, w: z,
                 prop_rows={"T": {"name": "木桌"}, "B": {"name": "box"}})
    assert not cp.covered_by_prop(ctx, "木桌下") and cp.covered_by_prop(ctx, "under the box")


def test_pictures_in_other_clothes_say_so():
    rows = [{"role": r, "entity_id": "LEAD"} for r in ("character", "character_wardrobe")]
    plain = bkm.reference_use_lines(rows, {})
    now = bkm.reference_use_lines(rows, {}, worn_now={"LEAD": "T-shirt"})
    assert "锁定该人物的服装形制" in plain[1] and "锁定该人物的服装形制" not in now[1]
    assert all("现在没有穿" in line for line in now)


def test_commas_inside_an_english_pose():
    ids = {"Len": "LEN", "Lead": "LEAD"}.get
    assert cp.posture_pairs("Len=standing at the table, across from Lead;Lead=seated", lambda n: ids(n, "")) == [
        ("LEN", "standing at the table, across from Lead"), ("LEAD", "seated")]
    assert cp.posture_pairs("Len=站, Lead=坐", lambda n: ids(n, "")) == [("LEN", "站"), ("LEAD", "坐")]
