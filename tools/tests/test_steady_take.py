"""STEADY_TAKE_V1 (ROAN "Everyday finds" E02, owner 2026-12-16: "the cuts are far too frequent, it made me dizzy")."""
from __future__ import annotations

import copy
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
for p in (ROOT / "lines" / "nalu" / "runtime" / "tools", ROOT / "tools", ROOT):
    if str(p) not in sys.path:
        sys.path.insert(0, str(p))

import build_keyframe_manifest as bkm  # noqa: E402
import director_pass as dp  # noqa: E402
import opus_screenplay_writer as w  # noqa: E402
import screenplay_compile as spc  # noqa: E402
import staging_review as sr  # noqa: E402
import steady_take as st  # noqa: E402
from tools import h3_scene_chunk as hc  # noqa: E402
from tools import h3_six_section as six  # noqa: E402

CAST = {"episode": "E99", "dialogue_language": "zh",
        "cast": [{"id": "CHAR-A", "name": "阿拾", "english_name": "Ashi", "gender": "女"},
                 {"id": "CHAR-L", "name": "老叟", "english_name": "Old Man", "gender": "男"},
                 {"id": "CHAR-C", "name": "陈七", "english_name": "Chenqi", "gender": "男"}],
        "props": [{"id": "PROP-X", "name": "信", "owner": "CHAR-A", "hand": "右手", "description": "一封信"}],
        "locations": [{"id": "LOC-R", "name": "厨房", "ambience": "雨声"}]}

SCRIPT = """
## S01 厨房 · 夜 · 油灯
@card goal[阿拾]=问清楚 | obstacle=老叟不答 | turn=他说了 | type=坦白 | mood=tender
@站位 阿拾=坐在桌边 | 老叟=站在桌尾 | 侧=阿拾:左;老叟:右 | 物=信@桌上
阿拾（对老叟）：这封信你看过没有？
@接 入=阿拾把信推过去 | 出=阿拾收回手
老叟（对阿拾）：我在阳光房里找到的。 #同镜
@接 应=回她 | 入=老叟低头看信 | 出=老叟把信推回来
阿拾（对老叟）：那你为什么不拆开？ #同镜
@接 应=追问 | 入=阿拾按住信 | 出=阿拾抬起头
老叟绕过桌尾，走到阿拾的另一边。
老叟（对阿拾）：没有人说过是给我的。
@接 应=回她 | 入=老叟站到阿拾身边 | 出=老叟的手搭上椅背 | 侧=老叟:左;阿拾:右
阿拾（对老叟）：是给你的。
@接 应=告诉他 | 入=阿拾把信递上去 | 出=阿拾松开手
"""


def compiled(script: str = SCRIPT) -> dict:
    out = spc.compile_screenplay(spc.parse(script), CAST, {}, {}, episode="E99", en_fallback=True)
    return out["contract"]


def directed(script: str = SCRIPT) -> dict:
    return dp.direct(compiled(script), force=True, aspect="9:16")[0]


def test_the_mark_and_the_sides_reach_the_contract():
    shots = compiled()["shots"]
    assert [st.held(s) for s in shots] == [False, True, True, False, False]
    assert "同镜" not in str([s["prompt_spec"].get("beat_role") for s in shots])
    assert [st.sides(s)["CHAR-L"] for s in shots] == ["right", "right", "right", "right", "left"]  # he walked round
    assert st.parse_sides("Lead:左; Len：画面右侧;Jo=中;x:上") == {"Lead": "left", "Len": "right", "Jo": "middle"}


def test_a_close_up_and_a_first_row_are_always_cuts():
    script = SCRIPT.replace("这封信你看过没有？", "这封信你看过没有？ #同镜").replace(
        "阿拾（对老叟）：那你为什么不拆开？ #同镜", "（无声）阿拾的手按住信。 #插入 #同镜\n阿拾（对老叟）：那你为什么不拆开？ #同镜")
    shots = compiled(script)["shots"]
    insert = next(i for i, s in enumerate(shots) if s["prompt_spec"]["beat_role"] == "INSERT")
    assert not st.held(shots[0]) and not st.held(shots[insert]) and not st.held(shots[insert + 1])


def test_a_silent_row_folded_into_a_line_keeps_the_cut_in_front_of_it():
    silent = {"kind": "silent", "actions": [{"text": "x"}], "tags": []}
    line = {"kind": "dialogue", "actions": [], "reactions": [], "lead_in": [], "props": [], "tags": [], "same_take": True}
    spc._fold_into(line, silent, "next")
    assert line["same_take"] is False
    line = {**line, "same_take": False, "folded": []}
    spc._fold_into(line, {**silent, "same_take": True}, "prev")
    assert not line["same_take"]


def test_one_take_is_one_picture_with_both_people_in_it():
    shots = directed()["shots"]
    take = shots[:3]
    assert len({(s["shot_size"], s["prompt_spec"]["camera_plan"]["shot_scale"], s["prompt_spec"]["camera_plan"].get("camera_side"))
                for s in take}) == 1
    for s in take:
        assert set(dp.visible_cast(s)) == {"CHAR-A", "CHAR-L"}
        quiet = next(c for c in ("CHAR-A", "CHAR-L") if c != dp.speaker_id(s))
        assert dp._cast_row(s, quiet)["face_visibility"] == dp.MASTER_LISTENER_FACE  # he answers in the same picture
    assert "take" not in (shots[3]["prompt_spec"].get("director") or {})


def test_a_clip_holds_takes_and_plans_no_cut_inside_one(monkeypatch):
    monkeypatch.setenv("NALU_H3_MAX_SHOTS_PER_UNIT", "2")
    shots = directed()["shots"]
    rows = hc.plan_chunks(shots)
    first = rows[0]
    assert len(first["shot_ids"]) >= 3  # three rows, one picture: the limit counts pictures
    assert first["held"][:3] == [False, True, True] and len(set(first["angles"])) == 1
    assert len(hc.planned_cut_times(first)) == len(first["shot_ids"]) - 1 - sum(first["held"])
    assert all(not st.held(next(s for s in shots if s["shot_id"] == r["shot_ids"][0])) for r in rows)
    assert six.cut_times({"scene_chunk": first}, "no cut marker here") == hc.planned_cut_times(first)


def test_people_on_sides_are_seen_from_one_side():
    shots = directed()["shots"]
    assert {hc.angle_for(s, ["CHAR-A", "CHAR-L"]) for s in shots} == {"MASTER"}
    names = {"CHAR-A": "Ashi", "CHAR-L": "Old Man"}
    assert st.side_words(shots[0], names, names) == "Ashi on the left of the frame, Old Man on the right"
    assert st.side_words(shots[4], names, names) == "Old Man on the left of the frame, Ashi on the right"
    trio = {"continuity": {"sides": {"CHAR-A": "left", "CHAR-L": "middle", "CHAR-C": "right"}}}
    assert [side for _, side in st.placed(trio, ["CHAR-C", "CHAR-L"])] == ["left", "right"]  # two of three in the frame
    both_left = {"continuity": {"sides": st.carry({"CHAR-A": "left", "CHAR-L": "right"}, "C:左;A:左", lambda x: "CHAR-" + x)}}
    assert [c for c, _ in st.placed(both_left, ["CHAR-A", "CHAR-C"])] == ["CHAR-C", "CHAR-A"]  # nearer the edge is named first
    assert st.side_words(trio, ["CHAR-A", "CHAR-L", "CHAR-C"], {**names, "CHAR-C": "Chenqi"}).endswith("Old Man in the middle, Chenqi on the right")
    assert st.listener_side(shots[0], "CHAR-A", "CHAR-L") == "right" and st.listener_side(shots[4], "CHAR-A", "CHAR-L") == "left"
    contract = {"character_entities": [{"character_id": c, "canonical_name": n} for c, n in names.items()]}
    line = bkm.keyframe_sides(shots[0]["prompt_spec"], list(names), contract)
    assert "Ashi在画面左侧" in line and "Old Man on the right" in line
    assert bkm.keyframe_sides(shots[0]["prompt_spec"], ["CHAR-A"], contract) == ""


def test_the_prompt_writer_sees_one_shot_with_several_beats():
    specs = [copy.deepcopy(s["prompt_spec"]) for s in directed()["shots"][:3]]
    facts = six.facts({"duration_seconds": 12, "ordered_prompt_specs": specs, "character_entities": [
        {"character_id": "CHAR-A", "english_name": "Ashi"}, {"character_id": "CHAR-L", "english_name": "Old Man"}], "scene_chunk": {
        "shot_ids": ["a", "b", "c"], "starts": [0.0, 4.0, 8.0], "held": [False, True, False], "angles": ["MASTER"] * 3,
        "lines": [{"shot_id": x, "speaker_id": ""} for x in "abc"]}}, "[Shot 2] At 00:08.000 x", [])
    assert [(r["shot"], r["from_s"], r["to_s"], "same_shot_goes_on" in r) for r in facts["shots"]] == [
        (1, 0.0, 4.0, False), (1, 4.0, 8.0, True), (2, 8.0, 12.0, False)]
    assert "on the left of the frame" in facts["shots"][0]["who_is_on_which_side"]


def test_a_script_without_the_marks_is_planned_as_before():
    plain = SCRIPT.replace(" #同镜", "").replace(" | 侧=阿拾:左;老叟:右", "").replace(" | 侧=老叟:左;阿拾:右", "")
    contract = directed(plain)
    assert not any(st.held(s) or st.sides(s) or "take" in (s["prompt_spec"].get("director") or {}) for s in contract["shots"])
    assert not any("held" in r for r in hc.plan_chunks(contract["shots"]))


def test_a_quiet_scene_cut_at_every_line_is_told_once_and_an_argument_is_not():
    def scene(mood, held):
        shots = [{"shot_id": f"S{i}", "scene_id": "S01", "prompt_spec": {"same_take": held and i % 2 == 1}} for i in range(10)]
        return {"shots": shots, "pacing_scene_plan": [{"scene_id": "S01", "mood": mood}]}
    assert "切了 10 个画面" in sr.rhythm(scene("tender", False), lambda s: 3.5)["findings"][0]
    assert not sr.rhythm(scene("tender", True), lambda s: 3.5)["findings"]
    assert not sr.rhythm(scene("tension", False), lambda s: 3.5)["findings"]


def test_a_swap_without_a_walk_is_told():
    shots = compiled()["shots"]
    assert not sr.rhythm({"shots": shots}, lambda s: 4)["findings"]  # he walks round the table
    for s in shots:
        s["prompt_spec"]["action"]["primary_action"] = s["prompt_spec"]["action"]["completion_state"] = "阿拾抬头"
    assert "换了左右" in sr.rhythm({"shots": shots}, lambda s: 4)["findings"][0]


def test_the_writer_is_told_to_let_the_scene_set_the_rhythm():
    own, customer = w.system_prompt(ROOT, target=90), w.system_prompt(ROOT, faithful=True, target=90, language="en")
    for text in (own, customer):
        assert "#同镜" in text and "侧=" in text and "轮到另一个人开口不是理由" in text
    assert "行数不是画面数" in customer and "约 4 秒一个" in own


def test_three_people_side_by_side_are_not_framed_waist_up_and_a_cut_changes_the_size():
    contract = directed(SCRIPT.replace("那你为什么不拆开？ #同镜", "那你为什么不拆开？"))
    a, b = contract["shots"][0], contract["shots"][2]  # the same two people on both sides of a cut
    assert a["shot_size"] != b["shot_size"]
    trio = SCRIPT.replace("侧=阿拾:左;老叟:右 |", "陈七=站在门口 | 侧=陈七:左;阿拾:中;老叟:右 |").replace(
        "阿拾（对老叟）：这封信你看过没有？", "陈七把灯递给阿拾，老叟回头看陈七。\n阿拾（对老叟）：这封信你看过没有？")
    first = directed(trio)["shots"][0]
    assert len(dp.visible_cast(first)) == 3 and first["shot_size"] in ("MEDIUM_WIDE", "WIDE")


def test_a_curtain_that_swings_is_no_fight_and_walking_in_is_an_entrance():
    import action_beats as ab
    import continuity_plan as cp
    assert not ab.is_combat("Lead lets go of the curtain, and it swings back against the window.")
    assert ab.is_combat("Diego swings the bat and strikes Raul's arm.")
    assert cp.ENTRANCE.search("Miri walks in from the kitchen") and not cp.ENTRANCE.search("She holds the letter in her hand")
