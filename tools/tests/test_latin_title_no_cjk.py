"""LATIN_TITLE_NO_CJK_V1 (El hombre de España E01, 2026-12-15): the opening title and the end card read
"EPISODIO 01 · 砸错的车" -- a Latin-script (en / es) series never burns a CJK episode title."""
from __future__ import annotations

import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
for _p in (ROOT / "lines" / "nalu" / "runtime" / "tools", ROOT / "skills" / "nalu-claude-code" / "scripts", ROOT):
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))

import nalu_opening_title as ot  # noqa: E402
import make_endcard as ec  # noqa: E402


class LatinTitleTests(unittest.TestCase):
    def test_opening_title_drops_a_cjk_episode_title(self):
        brief = {"title": "El hombre de España", "episode_title": "砸错的车"}
        self.assertEqual(ot.title_lines(brief, "E01", "es"), ("El hombre de España", "EPISODIO 01"))
        self.assertEqual(ot.title_lines({"episode_title": "La piedra"}, "E01", "es")[1], "EPISODIO 01 · La piedra")
        self.assertEqual(ot.title_lines({"episode_title": "砸错的车"}, "E01", "zh")[1], "第一集 · 砸错的车")

    def test_end_card_drops_a_cjk_episode_title(self):
        self.assertEqual(ec.latin_subtitle("EPISODIO 01 · 砸错的车", "es"), "EPISODIO 01")
        self.assertEqual(ec.latin_subtitle("EPISODE 01 · The Wrong Car", "en"), "EPISODE 01 · The Wrong Car")
        self.assertEqual(ec.latin_subtitle("第一集 · 砸错的车", "zh"), "第一集 · 砸错的车")
        self.assertEqual(ec.latin_subtitle("제1화 · 잘못된 차", "ko"), "제1화 · 잘못된 차")


if __name__ == "__main__":
    unittest.main()
