"""CAPTION_WORD_TIMES_V1 (ROAN "Everyday finds" E03, 2026-12-17): two lines heard as one stretch are timed by their words."""
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT), str(ROOT / "lines/nalu/runtime/tools"), str(ROOT / "tools")]

import build_burnin_subtitles as bbs  # noqa: E402


def words(*rows):
    return [{"word": w, "start": s, "end": e} for w, s, e in rows]


DOOR = {"start": 5.17, "end": 12.29, "text": "I was upstairs at ten. Who answered the door? I did.", "words": words(
    (" I", 5.17, 5.3), (" was", 5.3, 5.6), (" upstairs", 5.6, 6.1), (" at", 6.1, 6.3), (" ten.", 6.3, 6.7),
    (" Who", 7.4, 7.7), (" answered", 7.7, 8.1), (" the", 8.1, 8.3), (" door?", 8.3, 8.6),
    (" I", 11.74, 12.0), (" did.", 12.0, 12.29))}
LINES = [{"text": "I was upstairs at ten. Who answered the door?"}, {"text": "I did."}]


def test_the_answer_is_not_shown_before_it_is_said():
    (_, s1, e1), (_, s2, e2) = bbs.assign(LINES, [DOOR], 12.6, "en")
    assert (s1, e1) == (5.17, 8.6) and (s2, e2) == (11.74, 12.29)


def test_a_pause_without_punctuation_separates_two_speakers():
    seg = {"start": 1.1, "end": 5.8, "text": "stay in the kitchen I had the kettle on", "words": words(
        (" stay", 1.1, 1.5), (" in", 1.5, 1.7), (" the", 1.7, 1.9), (" kitchen", 1.9, 2.8),
        (" I", 4.5, 4.7), (" had", 4.7, 4.9), (" the", 4.9, 5.0), (" kettle", 5.0, 5.4), (" on", 5.4, 5.8))}
    out = bbs.assign([{"text": "Stay in the kitchen."}, {"text": "I had the kettle on."}], [seg], 6.3, "en")
    assert [(s, e) for _, s, e in out] == [(1.1, 2.8), (4.5, 5.8)]


def test_a_silence_hung_onto_the_next_word_is_a_pause():
    seg = {"start": 1.1, "end": 5.82, "text": "stay in the kitchen I had the kettle on", "words": words(
        (" stay", 1.1, 2.3), (" in", 2.3, 2.42), (" the", 2.42, 2.52), (" kitchen", 2.52, 2.84),
        (" I", 2.84, 4.92), (" had", 4.92, 5.12), (" the", 5.12, 5.26), (" kettle", 5.26, 5.5), (" on", 5.5, 5.82))}
    out = bbs.assign([{"text": "Stay in the kitchen."}, {"text": "I had the kettle on."}], [seg], 6.3, "en")
    assert [(s, e) for _, s, e in out] == [(1.1, 2.84), (4.52, 5.82)]


def test_without_word_times_nothing_changes():
    seg = {k: v for k, v in DOOR.items() if k != "words"}
    out = bbs.assign(LINES, [seg], 12.6, "en")
    assert out[0][1] == 5.17 and abs(out[1][2] - 12.29) < 1e-6 and out[0][2] == out[1][1]


def test_enough_segments_are_not_touched():
    segs = [{"start": 0.0, "end": 1.0, "text": LINES[0]["text"], "words": DOOR["words"][:9]},
            {"start": 3.0, "end": 4.0, "text": "I did.", "words": DOOR["words"][9:]}]
    assert [(s, e) for _, s, e in bbs.assign(LINES, segs, 5.0, "en")] == [(0.0, 1.0), (3.0, 4.0)]
