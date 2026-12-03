"""SD-BUG-1 (2026-12-03): every drawn string is glyph-checked; an uncovered string switches font, loses missing
symbols, or is dropped -- never tofu (text_glyphs.py, make_endcard, opening title)."""
from __future__ import annotations

import json
import sys
import tempfile
import unittest
import unittest.mock
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
for d in (ROOT / "lines" / "nalu" / "runtime" / "tools", ROOT / "skills" / "nalu-claude-code" / "scripts"):
    if str(d) not in sys.path:
        sys.path.insert(0, str(d))

import make_endcard  # noqa: E402
import nalu_opening_title as opening  # noqa: E402
import text_glyphs as tg  # noqa: E402

LATIN = next((f for f in ("/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
                          "/System/Library/Fonts/Supplemental/Arial.ttf") if Path(f).is_file()), None)
FULL = next((f for f in tg.font_chain("en") if tg.covers(f, "守夜人老高다음つづく")), None)


@unittest.skipUnless(LATIN and FULL, "needs a Latin face and a CJK face with kana + Hangul")
class GlyphChoiceTest(unittest.TestCase):
    def test_latin_font_lacks_cjk_and_the_chain_switches(self):
        self.assertEqual(tg.missing_chars(LATIN, "守夜人 A"), ["守", "夜", "人"])
        for text in ("守夜人老高", "다음 화에 계속", "つづく"):
            pick = tg.choose(text, "en", LATIN)
            self.assertEqual(pick["text"], text)
            self.assertNotEqual(pick["font"], LATIN)
            self.assertTrue(tg.covers(pick["font"], text))
            self.assertTrue(pick["warnings"][0].startswith("GLYPH_FALLBACK_FONT"))
        self.assertEqual(tg.choose("The Night Guard", "en", LATIN), {
            "text": "The Night Guard", "font": LATIN, "warnings": [], "switched": False, "missing": []})

    def test_uncoverable_symbols_are_stripped_letters_drop_the_string(self):
        chain = [LATIN]
        pick = tg.choose("Hi \U0010fffd there", "en", LATIN, chain=chain)
        self.assertEqual(pick["text"], "Hi there")
        self.assertTrue(pick["warnings"][0].startswith("GLYPH_MISSING_STRIPPED"))
        with unittest.mock.patch.object(tg, "_fc_list", return_value=[]):
            dropped = tg.choose("守夜人", "en", LATIN, chain=chain)
        self.assertIsNone(dropped["text"])
        self.assertTrue(dropped["warnings"][0].startswith("GLYPH_MISSING_STRING_DROPPED"))

    def test_end_card_draws_a_cjk_title_on_an_en_card_with_a_covering_font(self):
        with tempfile.TemporaryDirectory() as d:
            report: dict = {}
            png = Path(d) / "card.png"
            make_endcard.render_png("守夜人老高", "EPISODE 01", "en", LATIN, png, report=report)
            title = report["lines"][0]
            self.assertEqual((title["what"], title["drawn"]), ("title", "守夜人老高"))
            self.assertNotEqual(title["font"], LATIN)
            self.assertEqual(report["lines"][1]["font"], LATIN)          # Latin lines keep the Latin face
            self.assertTrue(any(w.startswith("GLYPH_FALLBACK_FONT:endcard_title") for w in report["warnings"]))
            self.assertTrue(png.is_file())

    def test_opening_title_png_and_roan_display_title(self):
        with tempfile.TemporaryDirectory() as d:
            rt = Path(d)
            (rt / "briefs").mkdir()
            (rt / "briefs" / "E01_PRODUCTION_BRIEF.json").write_text(json.dumps({"title": "守夜人老高"}), "utf-8")
            self.assertEqual(opening.load_brief(rt, "E01")["title"], "守夜人老高")
            (rt / "series").mkdir()
            (rt / "series" / "ROAN_JOB.json").write_text(json.dumps(
                {"status": "ACTIVE", "display_title": "The Night Guard"}), "utf-8")
            brief = opening.load_brief(rt, "E01")
            self.assertEqual((brief["title"], brief["brief_title"]), ("The Night Guard", "守夜人老高"))
            layout = opening.render_overlay_png("守夜人老高", "", FULL, 720, 1280, rt / "t.png")
            self.assertEqual(layout["episode_font_px"], 0)


if __name__ == "__main__":
    unittest.main()
