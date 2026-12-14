"""A redo for oily skin must preserve props and set details in H3 prompts."""
from __future__ import annotations

import unittest

from tools import h3_provider_prompt_renderer as renderer
from tools import redo_prompt_revision as rev
from tools.h3_provider_english_contract import REDO_FINDING_SENTENCES

PROPS = ("Props: half of a dark ebony tally, its broken edge worn shiny, the character for marquis carved on the face "
         "and a scorch mark on the back; the tally is inside Chen Qi's sleeve.")


class SkinSheenScopeTest(unittest.TestCase):
    def test_full_prop_clause_survives_redo(self):
        self.assertEqual(rev.remove_conflicts(PROPS, ["skin_sheen"]), (PROPS, []))
        sentence = REDO_FINDING_SENTENCES["skin_sheen"]
        revision = {"findings": ["skin_sheen"], "sentences": [sentence]}
        text, note = renderer.apply_redo_revision(PROPS, revision)
        self.assertEqual(text, f"{PROPS}\n\n{rev.HEAD_EN}\n{sentence}\n")
        self.assertFalse(any("removed" in change for change in note["changes"]))

    def test_personal_appearance(self):
        for phrase in ("oily skin", "glossy skin", "shiny skin", "oily forehead", "dewy face", "shiny nose",
                       "glistening cheeks", "shiny hair", "wet-looking hair", "sweat-sheened forehead",
                       "Her skin is glossy and dewy", "His cheeks look shiny", "The woman's face is slightly oily",
                       "她的额头泛着油光"):
            with self.subTest(phrase=phrase):
                text, changes = rev.remove_conflicts(phrase, ["skin_sheen"])
                self.assertRegex(text, r"matte|dry|干爽")
                self.assertEqual(changes[0]["finding"], "skin_sheen")
                self.assertEqual(rev.remove_conflicts(text, ["skin_sheen"]), (text, []))

    def test_objects_and_lighting(self):
        for text in ("A glossy lacquer box beside her face.", "Wet stone steps glistening in the rain.",
                     "A polished bronze mirror, its face shiny.", "A lamp-lit paper window shines on his forehead.",
                     "Her hair brushes a shiny metal clasp.", "Water pools on the oily stone.",
                     "The shiny face of the clock.", "The clock's face is shiny.", "A glossy hair pin.", "灯下的漆盒泛着油光。"):
            with self.subTest(text=text):
                self.assertEqual(rev.remove_conflicts(text, ["skin_sheen"]), (text, []))

    def test_mixed_sentence(self):
        text = "She lifts a glossy lacquer box to her oily face, and her hair is shiny beside the polished mirror."
        revised, changes = rev.remove_conflicts(text, ["skin_sheen"])
        self.assertEqual(revised, text.replace("oily", "matte").replace("shiny", "dry"))
        self.assertEqual([c["removed"] for c in changes], ["oily", "shiny"])
        text = "Her face is shiny and glossy lacquer reflects light."
        self.assertEqual(rev.remove_conflicts(text, ["skin_sheen"])[0], text.replace("shiny", "matte"))

    def test_existing_constraints_and_protected_lines(self):
        text = f"{renderer.SKIN_FINISH_NEGATIVE}.\n@Image1 shows glossy hair.\n<d>Her face is shiny.</d>"
        self.assertEqual(rev.remove_conflicts(text, ["skin_sheen"]), (text, []))

    def test_other_ambiguous_conflicts(self):
        for finding, keep, conflict in (
            ("push_in", "The hand pushes in a packet.", "The camera pushes in on her."),
            ("silent_speech", "The murmur of water fills the room.", "She whispers."),
            ("plate_is_photographic_not_illustrated", "玉佩光洁无瑕。", "皮肤光洁无瑕。"),
        ):
            with self.subTest(finding=finding):
                revised, changes = rev.remove_conflicts(keep + " " + conflict, [finding])
                self.assertEqual(revised, keep)
                self.assertEqual(changes, [{"finding": finding, "removed": conflict}])
