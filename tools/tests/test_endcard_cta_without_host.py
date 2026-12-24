"""CTA_WITHOUT_HOST_V1 (ROAN job_da7519b5, 2026-12-23): the customer's card line "Watch the lead live ·" was written
for a host name and a room link the order did not give; the card shows "Watch live" (the Everyday finds rule,
2026-12-16) -- the maintainer re-cut the delivered file by hand to get there."""
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SCRIPTS = ROOT / "skills" / "nalu-claude-code" / "scripts"
if str(SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SCRIPTS))

import make_endcard as me  # noqa: E402


def test_no_host_no_link_reads_watch_live():
    assert me.brief_line({"end_card_line": "Watch the lead live ·"}) == "Watch live"
    assert me.brief_line({"end_card_line": "Watch the host live |"}) == "Watch live"


def test_a_host_name_in_the_brief_takes_the_placeholder():
    assert me.brief_line({"end_card_line": "Watch the lead live ·", "host_name": "Mia"}) == "Watch Mia live"


def test_other_lines_are_unchanged():
    assert me.brief_line({"end_card_line": "Watch live · roan.life/123"}) == "Watch live · roan.life/123"
    assert me.brief_line({"end_card_line": "Follow  for part 2"}) == "Follow for part 2"
    assert me.brief_line({"end_card_line": "未完待续"}) == "未完待续"
    assert me.brief_line({"end_card_line": "The lead returns"}) == "The lead returns"
    assert me.brief_line({}) is None and me.brief_line({"end_card_line": " · "}) is None
