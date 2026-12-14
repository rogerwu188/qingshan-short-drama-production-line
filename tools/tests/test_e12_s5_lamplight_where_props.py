"""焚骨宴 E12 S5 block (E12_CODE_BLOCKER_20261214_S5_LAMPLIGHT_COMBAT, .11, 2026-12-14) on the real E12 script.

- SWEEP_NOT_STRIKE_V1: 「光先扫过街边的湿石板」 made the silent lamplight shot a fight (handheld, impact sound).
- KNEEL_INTO_V1 + STALE_WHERE_NO_POSTURE_V1: 陈七 knelt in the straw (膝盖落进草里) yet stayed "outside the door, one
  hand through the gap" for the whole scene.
- HELD_POSE_NOT_WHERE_V1: the reaction 「随即把纸攥紧」 became 陈七's where after the paper had gone to 阿拾.
- PROP_IN_HAND_V1: 「暴病处置纸@陈七.手」 was a place ("in Chen Qi's hand") while the hold sentence said "hands empty".
- WHERE_FOLLOWS_ACTION_V1: 阿拾 climbed onto the cart (爬上板车，蜷在篮边) and kept "standing beside the basket".
- ACTION_AFTER_LINE_V1: an action written after its line (陈七把洗衣篮横着推上板车) was played before it.
"""
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
for p in (ROOT / "lines" / "nalu" / "runtime" / "tools", ROOT / "tools", ROOT):
    if str(p) not in sys.path:
        sys.path.insert(0, str(p))

import action_beats as ab  # noqa: E402
import continuity_plan as cp  # noqa: E402
import screenplay_compile as sc  # noqa: E402
from tools import h3_scene_chunk as hc  # noqa: E402

FX = ROOT / "tools" / "tests" / "fixtures" / "fgy_e12"
LAMP = "街口一星灯火动了，一晃一晃向府衙门前靠近，光先扫过街边的湿石板，再往石阶这边移过来。"


def _contract():
    return sc.compile_screenplay(sc.parse((FX / "E12_SCREENPLAY.md").read_text(encoding="utf-8")),
                                 sc.read_light_yaml((FX / "E12_CAST_PROPS.yaml").read_text(encoding="utf-8")), {}, {},
                                 episode="E12", en_fallback=True)["contract"]


def _people():
    return {s["shot_id"]: (s["prompt_spec"].get("continuity") or {}).get("people") or {}
            for s in _contract()["shots"]}


def test_sweep_is_not_a_strike():
    assert ab.combat_words(LAMP) == []
    assert ab.combat_words("她抬眼扫向站在侧后的人") == []
    assert ab.combat_words("尾端的骨锤横扫过广场，砸在她胸口", loose=True)       # inside a fight it still counts
    assert ab.combat_words("他拔刀扫向对方")                                  # a weapon word still makes it a fight


def test_lamplight_shot_is_not_a_fight():
    shot = {"shot_id": "E12-S04-04", "prompt_spec": {"beat_role": "", "action": {
        "action_kind": "NON_COMBAT", "primary_action": LAMP}}}
    assert not hc.is_fight_shot(shot)
    assert not hc.is_movement_shot(shot, set())


def test_unsided_hand_is_held():
    assert cp.parse_prop_states("暴病处置纸@陈七.手") == [{"name": "暴病处置纸", "holder": "陈七", "hand": "", "place": ""}]
    assert cp.parse_prop_states("药布@陈七.掌心")[0]["holder"] == "陈七"
    assert cp.parse_prop_states("铜镜@阿拾.左手")[0] == {"name": "铜镜", "holder": "阿拾", "hand": "left", "place": ""}
    assert cp.parse_prop_states("暴病处置纸@阿拾.手边")[0]["place"] == "阿拾.手边"      # beside her hand: a place


def test_gripping_a_thing_is_not_a_pose():
    assert cp.reaction_pose("低头看纸，眉毛一下抬起来，随即把纸攥紧") == ""
    assert cp.where_without_held("站在她外侧，随即把纸攥紧") == "站在她外侧"
    assert cp.reaction_pose("后退半步") == "后退半步"


def test_relocation_clause_needs_the_subjects_own_sentence():
    assert cp.relocation_clause("阿拾把纸换到左手；她撑着车沿爬上板车，蜷在篮边。", "阿拾", ["陈七"]) == "蜷在篮边"
    assert cp.relocation_clause("门缝里那只手先把一只油纸药包推进来。", "阿拾", ["陈七"]) == ""
    assert cp.relocation_clause("篮底旧纸里露出半页素纸，四个浓墨字压在纸的下半。", "陈七", ["阿拾"]) == ""
    assert cp.relocation_clause("陈七把她扶到车边。", "陈七", ["阿拾"]) == ""


def test_e12_chenqi_kneels_inside_and_ashi_on_the_cart():
    people = _people()
    for sid in ("E12-S01-03", "E12-S01-04", "E12-S01-07"):
        chen = people[sid]["CHAR-CHENQI"]
        assert chen["posture"] == "kneeling", (sid, chen)
        assert "门外" not in chen["where"], (sid, chen)
    assert "门外" in people["E12-S01-01"]["CHAR-CHENQI"]["where"]          # the first shot opens outside
    assert people["E12-S01-02"]["CHAR-ASHI"]["where"].startswith("侧卧在草上")  # nobody else's action moves her
    for sid, row in people.items():
        if "CHAR-CHENQI" in row:
            assert "攥紧" not in row["CHAR-CHENQI"]["where"], (sid, row)
    assert people["E12-S02-07"]["CHAR-ASHI"]["where"] == "蜷在篮边"


def test_e12_paper_in_chenqi_hand_is_held():
    shots = {s["shot_id"]: s for s in _contract()["shots"]}
    props = (shots["E12-S02-03"]["prompt_spec"]["continuity"] or {}).get("props") or []
    paper = next(r for r in props if r["name"] == "暴病处置纸")
    assert paper["start"].get("holder") == "CHAR-CHENQI", paper


def test_e12_action_written_after_the_line():
    shots = {s["shot_id"]: s for s in _contract()["shots"]}
    assert shots["E12-S02-04"]["prompt_spec"]["action"].get("after_line") is True
    assert not shots["E12-S02-01"]["prompt_spec"]["action"].get("after_line")


# ---- second S5 block (E12_CODE_BLOCKER_20261214_S5_RESIDUAL_STATE)
NAMES = {"CHAR-ASHI": "阿拾", "CHAR-CHENQI": "陈七", "CHAR-MENLI": "门吏", "CHAR-LIUMAMA": "刘嬷嬷"}


def test_e12_movers_climb_kneel_step_down():
    shots = {s["shot_id"]: s for s in _contract()["shots"]}
    assert "CHAR-ASHI" in hc.shot_movers(shots["E12-S02-06"]["prompt_spec"], NAMES)    # 爬上板车
    assert "CHAR-ASHI" in hc.shot_movers(shots["E12-S04-01"]["prompt_spec"], NAMES)    # 站 -> 跪在石阶下
    assert "CHAR-MENLI" in hc.shot_movers(shots["E12-S04-02"]["prompt_spec"], NAMES)   # 跨下两级石阶


def test_e12_gatekeeper_where_follows_his_step_down():
    people = _people()
    where = people["E12-S04-03"]["CHAR-MENLI"]["where"]
    assert "跨下" in where and "门框挡住" not in where, where


def test_obsolete_keyframe_prompt_is_parked(tmp_path):
    import build_keyframe_manifest as bkm
    prompts, frames = tmp_path / "prompts", tmp_path / "keyframes"
    prompts.mkdir()
    frames.mkdir()
    for sid in ("E12-S04-01", "E12-S04-04", "E12-S03-01"):
        (prompts / f"{sid}-KEYFRAME-V1.txt").write_text("x", encoding="utf-8")
    (frames / "E12-S03-01-keyframe-v1.png").write_bytes(b"png")        # already generated: history, stays
    moved = bkm.park_obsolete_keyframe_prompts(prompts, frames, {"E12-S04-01-KEYFRAME-V1"})
    assert len(moved) == 1 and "E12-S04-04" in moved[0]
    assert sorted(p.name for p in prompts.glob("*.txt")) == ["E12-S03-01-KEYFRAME-V1.txt", "E12-S04-01-KEYFRAME-V1.txt"]


def test_e12_entry_after_the_kneel_opens_kneeling():
    people = _people()
    assert people["E12-S04-01"]["CHAR-ASHI"]["posture"] == "kneeling"
    assert people["E12-S04-01"]["CHAR-ASHI"]["where"] == "跪在石阶下"


# ---- third S5 block (E12_CODE_BLOCKER_20261214_S5_PLAN_STATE_LOSS)
def test_inside_her_clothing_is_a_place_not_a_feeling():
    text = "Ashi pulls the folded paper from inside her clothing, slaps it onto Chen Qi's open palm."
    assert hc._no_inner(text) == text
    assert hc._no_inner("He reaches inside his robe.") == "He reaches inside his robe."
    assert hc._no_inner("Something cold stirs inside her.") == ""


def test_after_line_survives_preproduction():
    src = (ROOT / "lines/nalu/runtime/tools/build_nalu_preproduction.py").read_text(encoding="utf-8")
    assert '{"after_line": True} if source_action.get("after_line") is True' in src
