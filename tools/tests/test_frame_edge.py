"""FRAME_EDGE_V1 (ROAN "Everyday finds" E03, 2026-12-17): a medium shot is cut where its size says, not full length."""
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT), str(ROOT / "lines/nalu/runtime/tools")]

import build_keyframe_manifest as bkm  # noqa: E402
from tools import camera_grammar_policy as cgp  # noqa: E402


def rule(size, entry="She holds the letter and looks up", people=True):
    return cgp.shot_fixed_element_rule({"shot_size": size, "entry_state": entry}, {}, people)


def test_knees_up_frame_names_its_edge_and_drops_the_whole_room():
    r = rule("MEDIUM_WIDE")
    assert r["mode"] == "AS_FRAMED" and "knees up" in r["picture_range_zh"]
    line = bkm.frame_edge_line(r, 3)
    assert "膝盖" in line and "不等距站成一排" in line and "no feet" in line
    assert "必须全部出现" not in bkm.fixed_elements_prompt_line(r, "FIXED-1")


def test_a_single_person_gets_no_staging_sentence():
    line = bkm.frame_edge_line(rule("MEDIUM"), 1)
    assert "腰或胯" in line and "一排" not in line


def test_full_length_stays_where_the_feet_are_the_story():
    for entry in ("他跪在地上", "She comes down the steps", "他一脚踢开门"):
        r = rule("MEDIUM_WIDE", entry)
        assert r == cgp.fixed_element_rule("MEDIUM_WIDE") and bkm.frame_edge_line(r, 2) == ""


def test_a_half_step_forward_does_not_need_the_feet():
    assert rule("MEDIUM_WIDE", "She takes half a step forward past Jo")["mode"] == "AS_FRAMED"


def test_wider_scales_objects_and_hands_are_unchanged():
    for size in ("WIDE", "FULL", "EXTREME_CLOSE_UP"):
        assert rule(size) == cgp.fixed_element_rule(size)
    assert rule("MEDIUM", people=False) == cgp.fixed_element_rule("MEDIUM", people=False)
    assert rule("CLOSE_UP", people=cgp.HANDS) == cgp.fixed_element_rule("CLOSE_UP", people=cgp.HANDS)


def test_the_edge_line_carries_no_extend_word():
    for size in cgp.CUT_SCALES:
        assert not bkm.has_forbidden_word(bkm.frame_edge_line(rule(size), 3))
