"""The Ransom of Red Chief E01 S5 (2026-12-15): two engine-added meanings in the planned H3 prompts.

EXCITED_TREMBLE_V1: "trembling with excitement" is not a fragile ("tearful and frightened") persona.
SHORT_NAME_ACTOR_V1: business that opens with another person's short name keeps that actor."""
from __future__ import annotations

import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
for _p in (ROOT / "lines" / "nalu" / "runtime" / "tools", ROOT):
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))

import voice_persona as vp  # noqa: E402
from tools import performance_variety as pv  # noqa: E402


class ExcitedTrembleTests(unittest.TestCase):
    def test_excited_tremble_is_not_fragile(self):
        johnny = ("an adult man's voice, loud and high-set, firing sentences in bursts, trembling with excitement, "
                  "rising into a war-cry when he declares himself")
        self.assertNotIn("fragile", vp.traits(johnny))
        self.assertNotIn("fragile", vp.traits("兴奋得声音发颤的成年男声"))
        self.assertNotIn("fragile", vp.traits("a voice shaking with rage"))   # no tremble stem: unchanged anyway

    def test_frightened_tremble_stays_fragile(self):
        self.assertIn("fragile", vp.traits("a thin voice, trembling and catching"))
        self.assertIn("fragile", vp.traits("声音发颤，带哭腔"))
        self.assertIn("fragile", vp.traits("trembling with excitement, then tearful"))   # tearful is its own word
        self.assertIn("fragile", vp.traits("excited at first; later her voice trembles"))  # other clause


class ShortNameActorTests(unittest.TestCase):
    def test_another_persons_first_name_keeps_that_actor(self):
        out = pv.business_sentence("Johnny Dorset", "Bill looks at the rearview mirror and slowly starts the car",
                                   ["Johnny Dorset", "Bill Driscoll"])
        self.assertEqual(out, "While Johnny Dorset speaks, Bill Driscoll looks at the rearview mirror and slowly "
                              "starts the car.")

    def test_speakers_own_short_name_is_the_speaker(self):
        out = pv.business_sentence("Johnny Dorset", "Johnny grins and waves the stick", ["Bill Driscoll"])
        self.assertEqual(out, "While speaking, Johnny Dorset grins and waves the stick.")

    def test_ordinary_words_and_lowercase_are_not_names(self):
        out = pv.business_sentence("Johnny Dorset", "will not let go of the stick", ["Will Turner"])
        self.assertEqual(out, "While speaking, Johnny Dorset will not let go of the stick.")
        out = pv.business_sentence("Sam Howard", "Slowly turns the key", ["Bill Driscoll"])
        self.assertEqual(out, "While speaking, Sam Howard slowly turns the key.")


if __name__ == "__main__":
    unittest.main()
