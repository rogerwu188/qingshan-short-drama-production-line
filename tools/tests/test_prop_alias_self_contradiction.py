"""焚骨宴 E10 S5 block (2026-12-12, E10_CODE_BLOCKER_20261212_PROP_ALIAS_CAST) on the real E10 writer files.

* PROP_ALIAS_TOKEN_V1: 时辰纸's one-character alias 「纸」 (owner 沈彻) matched inside 秋雁's 「废纸」 and made 沈彻, who
  had left the scene before, the target of her folding her own scrap -- three people forced into S03-04;
* AUTHORED_ONE_END_V1: 出 vs 收 told H3 two different last frames (VU-018 stops at the door / pushes it and goes out;
  VU-021 hand in mid-air / hand back at her side) and a speaker 背对着她说话 in a shot that faces him to her -- 出 wins,
  the contradicting 收 / turned-away clause is dropped and the writer is told once through S1 CONTINUITY feedback;
* ENTRY_POSTURE_V1: 入=…往下蹲 opened S02-11 "standing one step in front of the desk" (VU-019).
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
RT_TOOLS = ROOT / "lines" / "nalu" / "runtime" / "tools"
if str(RT_TOOLS) not in sys.path:
    sys.path.insert(0, str(RT_TOOLS))

import continuity_plan as cp  # noqa: E402
import screenplay_compile as sc  # noqa: E402

FX = ROOT / "tools" / "tests" / "fixtures" / "screenplay_prop_alias_e10"


def _read(name: str) -> str:
    return (FX / name).read_text(encoding="utf-8")


@pytest.fixture(scope="module")
def e10() -> dict:
    return sc.compile_screenplay(sc.parse(_read("E10_SCREENPLAY.md")), sc.read_light_yaml(_read("E10_CAST_PROPS.yaml")),
                                 sc.read_light_yaml(_read("SERIES_CARD.yaml")),
                                 sc.yaml_blocks_in_markdown(_read("E10_OUTLINE.md")), episode="E10",
                                 translations=json.loads(_read("E10_SCREENPLAY_EN.json")), en_fallback=True)


def _shot(compiled: dict, sid: str) -> dict:
    return next(s for s in compiled["contract"]["shots"] if s["shot_id"] == sid)


def _owners_and_scene():
    props = sc.read_light_yaml(_read("E10_CAST_PROPS.yaml"))
    cast = sc.Cast(props["cast"])
    owners = {n: r["owner"] for r in props["props"] if r.get("owner") for n in [r["name"]] + list(r.get("aliases") or [])}
    scene = sc.parse(_read("E10_SCREENPLAY.md"))["scenes"][-1]
    return cast, owners, scene


# ------------------------------------------------------------------ PROP_ALIAS_TOKEN_V1
def test_blocker_repro_no_absent_owner_target():
    cast, owners, scene = _owners_and_scene()
    seal = next(i for i in scene["items"] if i.get("kind") == "action" and "湿封条" in i.get("text", ""))
    assert "CHAR-HOUYE" not in sc.interaction_participants(seal["text"], scene, cast, owners, [])
    assert sc.interaction_participants("把那张废纸折起来塞进怀里。", scene, cast, owners, []) == []


def test_one_char_alias_is_a_word_of_its_own_only():
    names = ["时辰纸", "纸", "沾墨废纸", "废纸"]
    found = lambda t: [n for _i, _j, n in cp.name_spans(t, names, solo={"纸"})]  # noqa: E731
    assert found("把那张废纸折起来") == ["废纸"]
    assert found("一张素纸") == []            # inside another noun
    assert found("阿拾伸手把那张纸抽了过去") == ["纸"]  # after a measure word
    assert found("纸角被捏出一道折") == ["纸"]       # clause start
    assert found("沾墨废纸和时辰纸") == ["沾墨废纸", "时辰纸"]  # longest first, spans never reused


def test_props_named_in_masks_alias_inside_longer_noun():
    rows = {r["id"]: r for r in sc.read_light_yaml(_read("E10_CAST_PROPS.yaml"))["props"]}
    assert cp.props_named_in("把那张废纸折起来塞进怀里", rows) == ["PROP-FEIZHI"]
    assert "PROP-SHICHENZHI" in cp.props_named_in("沈彻把那张纸推到她面前", rows)
    assert "PROP-SHICHENZHI" not in cp.props_named_in("一张素纸", rows)


def test_alias_owner_not_in_scene_is_never_pulled_in():
    cast, owners, scene = _owners_and_scene()
    # 时辰纸 by its full name, owner 沈彻 -- not in S03's @站位: no target
    assert sc.interaction_participants("秋雁一把抢过时辰纸。", scene, cast, owners, []) == []


def test_e10_s03_04_cast_without_departed_owner(e10):
    shot = _shot(e10, "E10-S03-04")
    cast = [r["character_id"] for r in shot["prompt_spec"]["cast"]]
    assert "CHAR-HOUYE" not in cast
    assert not any(r["shot_id"] == "E10-S03-04" and "CHAR-HOUYE" in r["participants"]
                   for r in e10["report"]["interactions"])
    assert not any(w.startswith("ENTRANCE_UNSHOWN:E10-S03-04") for w in e10["report"]["warnings"])


# ------------------------------------------------------------------ AUTHORED_ONE_END_V1
def test_end_state_conflict_kinds():
    assert sc.end_state_conflict("人走到门边停住，一只手搭在门框上，残签进了袖口", "推门出去，门半掩着") == "EXIT"
    assert sc.end_state_conflict("手推在半空，没有碰到茶托", "手垂回身侧，按回柜门") == "HAND"
    # consistent pairs (E08 S03-11 / E09 S03-11): 没离开 is no exit, walking off is no stop
    assert sc.end_state_conflict("手没有挪开，另一只手正把桌边的对牌推到纸旁", "人退开半步，手仍没离开纸面") == ""
    assert sc.end_state_conflict("阿拾把他的手腕压回膝上，再松手转身离开", "阿拾：走着，不回头") == ""
    assert sc.end_state_conflict("手还按在袖口上", "手按在袖口上") == ""


def test_turned_away_is_not_the_back_of_a_hand():
    perf = {"visible": "沈彻：下颌向陈七轻压", "end": "沈彻：手背向下压，示意木杖撤开"}
    assert sc.reconcile_authored(perf, "手背向下压，示意木杖撤开", listener_present=True) == (perf, [])


def test_e10_vu018_vu021_one_end_and_facing(e10):
    s0210 = _shot(e10, "E10-S02-10")["prompt_spec"]["action"]["performance"]["authored"]
    assert "end" not in s0210 and "visible" not in s0210  # 推门出去 vs 停住; 背对着她说话，没有回头
    s0302 = _shot(e10, "E10-S03-02")["prompt_spec"]["action"]["performance"]["authored"]
    assert "end" not in s0302 and s0302["visible"].startswith("阿拾：眼睛落在茶托上")
    warn = [w for w in e10["report"]["warnings"] if w.startswith("AUTHORED_SELF_CONTRADICTION")]
    assert warn == ["AUTHORED_SELF_CONTRADICTION:E10-S02-10:END_EXIT+TURNED_AWAY",
                    "AUTHORED_SELF_CONTRADICTION:E10-S03-02:END_HAND"]
    craft = [c for c in e10["report"]["craft_feedback"] if c.startswith("SCRIPT_CRAFT_REVISE:CONTINUITY")]
    assert craft and "AUTHORED_SELF_CONTRADICTION@S02-10+S03-02" in craft[0]
    assert "AUTHORED_SELF_CONTRADICTION" in e10["report"]["craft_feedback_fix"]["CONTINUITY"]


def test_first_draft_precheck_sends_it_back(e10):
    """FIRST_DRAFT_PRECHECK_V1 forwards SCRIPT_CRAFT_REVISE codes as blockers: the writer fixes it in S1, not at S5."""
    sys.path.insert(0, str(ROOT / "skills" / "nalu-claude-code" / "scripts"))
    import opus_screenplay_writer as w  # noqa: PLC0415
    texts = {"SERIES_CARD.yaml": _read("SERIES_CARD.yaml"), "E10_OUTLINE.md": _read("E10_OUTLINE.md"),
             "E10_SCREENPLAY.md": _read("E10_SCREENPLAY.md"), "E10_CAST_PROPS.yaml": _read("E10_CAST_PROPS.yaml")}
    pre = w.precheck_report(texts, "E10", engine=ROOT)
    assert not pre.get("error"), pre.get("error")
    assert any("AUTHORED_SELF_CONTRADICTION@S02-10+S03-02" in b for b in pre["blockers"])


# ------------------------------------------------------------------ ENTRY_POSTURE_V1
def test_e10_vu019_opens_crouching_not_at_the_desk(e10):
    people = _shot(e10, "E10-S02-11")["prompt_spec"]["continuity"]["people"]
    assert people["CHAR-ASHI"]["posture"] == "crouching"
    assert "案前" not in people["CHAR-ASHI"]["where"]
