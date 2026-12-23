"""POSTURE_NAMED_ACTOR_V1 (ROAN order E01-S02-01, 2026-12-23): a posture verb belongs to the person its clause names.

「领班抬手指向走廊左侧的长椅，尼拉走过去坐下」 has The Lead as the shot's subject; the compiler seated The Lead, and the
next six shots held her seated while she worked the intercom (Nila, who sat, stayed standing)."""
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
RT = ROOT / "lines" / "nalu" / "runtime" / "tools"
if str(RT) not in sys.path:
    sys.path.insert(0, str(RT))

import continuity_plan as cp  # noqa: E402

LABELS = {"领班": "CHAR-LEAD", "The Lead": "CHAR-LEAD", "尼拉": "CHAR-NILA", "Nila": "CHAR-NILA", "阿拾": "C-ASHI"}
SEATED = next(p for p, posture in cp.POSTURE_CHANGE if posture == "seated")
STANDING = next(p for p, posture in cp.POSTURE_CHANGE if posture == "standing")


def actor(text: str, pattern, default: str = "CHAR-LEAD") -> str:
    return cp.posture_actor(text, pattern, LABELS.get, default)


def test_the_named_person_of_the_clause_sits():
    assert actor("领班抬手指向走廊左侧的长椅，尼拉走过去坐下，手搭在长椅上", SEATED) == "CHAR-NILA"


def test_a_dropped_subject_carries_from_the_clause_before():
    assert actor("尼拉看了领班一眼，走过去，坐下", SEATED) == "CHAR-NILA"


def test_no_name_in_front_keeps_the_shots_subject():
    assert actor("她走过去坐下", SEATED, "CHAR-NILA") == "CHAR-NILA"
    assert actor("站起身，把纸单塞回口袋", STANDING) == "CHAR-LEAD"
    assert actor("阿拾跪在堂心，领班站了起来", STANDING, "C-ASHI") == "CHAR-LEAD"
