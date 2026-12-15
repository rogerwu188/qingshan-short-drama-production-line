"""焚骨宴 E13 VU-006 (cluster-2 .301, 2026-12-15): S6 blocked before paid submit on
PROVIDER_PROMPT_RUNE_LIMIT_EXCEEDED:E13-VU-006:10035>10000 -- 35 runes over after every boilerplate trim.

Two more restatements are now trimmed as a last resort (only while the text is still over): the subject retention
line's repeated name ("fully_preserved - <name>'s face, hair and clothing.") and the voice definition tail
(", with the same timbre, pitch and age", already said by "uses this one voice").  Dialogue, bindings and the
subject / voice definitions themselves stay."""
from __future__ import annotations

import re
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from tools import h3_prompt_fit  # noqa: E402

FIXTURE = (ROOT / "tools" / "tests" / "fixtures" / "h3_prompt_fit" / "E08_VU005_SCENE_CHUNK_10034.txt").read_text(
    encoding="utf-8")


class LastResortTrimTest(unittest.TestCase):
    def setUp(self):
        # the real chunk after every earlier trim, padded with story text to the E13 VU-006 shape (35 over)
        base = FIXTURE
        for _name, trim in h3_prompt_fit.TRIMS:
            base = trim(base)
        self.assertLess(len(base), 10_000)
        self.base = base
        self.over = base.replace("\n\noverall_soundscape:", " " + "x" * (10_035 - len(base) - 1)
                                 + "\n\noverall_soundscape:", 1)
        self.assertEqual(len(self.over), 10_035)

    def test_still_over_after_old_trims_now_fits(self):
        fitted, trims = h3_prompt_fit.fit_to_limit(self.over, last_resort=True)
        self.assertLessEqual(len(fitted), h3_prompt_fit.PROVIDER_RUNE_LIMIT)
        self.assertIn("SUBJECT_RETENTION_NAME_REPEAT", trims)
        self.assertEqual(h3_prompt_fit.protected_tokens(fitted), h3_prompt_fit.protected_tokens(self.over))
        self.assertIn("<Subject 1> (appears in [Shot 1], [Shot 2]): fully_preserved - face, hair and clothing.",
                      fitted)
        # subject definitions (names, faces, wardrobe) are untouched
        self.assertEqual(fitted.split("summary:")[0].replace(", with the same timbre, pitch and age", ""),
                         self.over.split("summary:")[0].replace(", with the same timbre, pitch and age", ""))
        self.assertEqual(re.findall(r"<d>.*?</d>", fitted, re.S), re.findall(r"<d>.*?</d>", self.over, re.S))

    def test_voice_tail_only_when_still_over(self):
        fitted, trims = h3_prompt_fit.fit_to_limit(self.over, last_resort=True)
        if "VOICE_SAME_TIMBRE_TAIL" not in trims:
            self.assertIn(", with the same timbre, pitch and age.", fitted)
        bigger = self.over.replace("x" * 10, "x" * 60, 1)
        fitted2, trims2 = h3_prompt_fit.fit_to_limit(bigger, last_resort=True)
        self.assertIn("VOICE_SAME_TIMBRE_TAIL", trims2)
        self.assertIn("every line S1 speaks uses this one voice.", fitted2)
        self.assertLessEqual(len(fitted2), h3_prompt_fit.PROVIDER_RUNE_LIMIT)

    def test_room_checks_keep_the_old_budget(self):
        fitted, trims = h3_prompt_fit.fit_to_limit(self.over)
        self.assertEqual(trims, [])
        self.assertEqual(fitted, self.over)

    def test_within_limit_unchanged(self):
        self.assertEqual(h3_prompt_fit.fit_to_limit(self.base, last_resort=True), (self.base, []))


if __name__ == "__main__":
    unittest.main()
