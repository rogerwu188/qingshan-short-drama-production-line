"""A skin redo must preserve prop facts, even within the same sentence."""
import pytest

from tools.h3_provider_prompt_renderer import apply_redo_revision
from tools.redo_prompt_revision import remove_conflicts


TALLY = ("Props: half of a dark ebony tally, its broken edge worn shiny, the character for marquis carved "
         "on the face and a scorch mark on the back; the tally is inside Chen Qi's sleeve.")


def test_tally_survives_filter_and_renderer():
    assert remove_conflicts(TALLY, ["skin_sheen"]) == (TALLY, [])
    revision = {"findings": ["skin_sheen"], "sentences": ["Keep skin matte."]}
    text, note = apply_redo_revision(TALLY, revision)
    assert text.startswith(TALLY + "\n")
    assert not any("removed" in change for change in note["changes"])


@pytest.mark.parametrize("phrase", [
    "oily skin", "glossy skin", "shiny skin", "oily forehead", "dewy face", "shiny nose",
    "glistening cheeks", "shiny hair", "Her skin is glossy and dewy", "His cheeks look shiny",
    "glossy black hair", "额头泛油光", "湿润的皮肤",
])
def test_skin_finish_rewritten(phrase):
    text, changes = remove_conflicts(phrase, ["skin_sheen"])
    assert ("matte" if phrase.isascii() else "自然") in text
    assert changes[0]["finding"] == "skin_sheen"


@pytest.mark.parametrize("phrase", [
    "She holds a glossy lacquer box near her face.", "Wet stone steps glistening in rain.",
    "A polished bronze mirror with a shiny rim.", "A lamp-lit paper window, shiny with rain.",
    "Oily water reflects the lamp.", "The shiny face of a clock.", "A sheen on the face of a coin.", "漆盒表面泛油光，玉石完美无瑕。",
])
def test_object_finish_unchanged(phrase):
    assert remove_conflicts(phrase, ["skin_sheen", "plate_is_photographic_not_illustrated"]) == (phrase, [])


def test_mixed_sentence_preserves_both_objects():
    sentence = "She holds a glossy box against her oily forehead and raises a shiny mirror."
    text, changes = remove_conflicts(sentence, ["skin_sheen"])
    assert text == sentence.replace("oily", "matte")
    assert changes == [{"finding": "skin_sheen", "removed": "oily"}]


def test_sweat_on_forehead_leaves_water_untouched():
    text, _ = remove_conflicts("Sweat on his forehead, sheen on the water.", ["skin_sheen"])
    assert text == "his forehead, sheen on the water."
