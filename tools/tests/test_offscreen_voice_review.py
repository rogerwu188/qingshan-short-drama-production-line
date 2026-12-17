"""OFFSCREEN_VOICE_REVIEW_V1 (ROAN "Everyday finds" E03 VU-006, 2026-12-17): a planned voice from the next room is not a
missing person.  Offline."""
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT), str(ROOT / "lines/nalu/runtime/tools"), str(ROOT / "tools")]

import nalu_qa_common as qa  # noqa: E402
import vlm_review_protocol as vlm  # noqa: E402

CTX = next(c for c in vars(qa).values() if isinstance(c, type) and hasattr(c, "unit_plot_items"))


def expectations(*shots):
    ctx = CTX.__new__(CTX)
    ctx.shots = {f"S{i}": {"prompt_spec": {"cast": cast}} for i, cast in enumerate(shots)}
    ctx.grouping_units = {"U": {"editorial_shot_ids": list(ctx.shots)}}
    ctx.seq19_expectations = lambda ids: {}
    return ctx.unit_plot_items()[0]["expectations"]


MIRI = {"character": "Miri", "face_visibility": "THREE_QUARTER_BUST"}
LEN_VOICE = {"character": "Len", "face_visibility": "OFFSCREEN_VOICE_ONLY"}


def test_a_voice_from_outside_is_not_expected_in_the_picture():
    e = expectations([MIRI, LEN_VOICE])
    assert e["principal_characters"] == ["Miri"] and e["offscreen_voices"] == ["Len"]


def test_somebody_seen_in_one_shot_is_expected_in_the_clip():
    e = expectations([MIRI, LEN_VOICE], [{"character": "Len", "face_visibility": "FRONT_FACE_VISIBLE"}])
    assert e["principal_characters"] == ["Len", "Miri"] and "offscreen_voices" not in e


def test_the_questions_say_so():
    q = vlm.QUESTIONNAIRES["post_gen_plot"]
    for k in ("principal_character_presence", "major_dialogue_presence"):
        assert "offscreen_voices" in q[k]["question"]
