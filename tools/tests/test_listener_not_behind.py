"""LISTENER_NOT_BEHIND_V1 (ROAN "Everyday finds" E03 clip 2, 2026-12-17): a listener in the picture is faced, not behind."""
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT), str(ROOT / "lines/nalu/runtime/tools")]

import build_keyframe_manifest as bkm  # noqa: E402
from tools import camera_grammar_policy as cgp  # noqa: E402


def test_listener_in_the_picture_is_opposite_the_speaker():
    line = cgp.keyframe_eyeline_line("Jo", "left", "the sister", listener_in_frame=True)
    assert "the sister不站在Jo身后" in line and "face each other" in line
    assert not bkm.has_forbidden_word(line)


def test_listener_outside_the_picture_is_unchanged():
    assert "身后" not in cgp.keyframe_eyeline_line("Jo", "left", "the sister")
