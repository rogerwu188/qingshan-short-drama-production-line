"""SKIN_SHEEN_SCOPE_V1 (焚骨宴 E12 VU-008, 2026-12-14): the skin_sheen redo correction removed the whole Props clause
of the ebony tally ("its broken edge worn shiny") -- shape, carving and scorch mark gone from the final prompt.

SKIN_FINISH_REWRITE_V1 (agent-pool trial t_7a3320949a124697): a skin redo rewrites the finish in place ("oily
forehead" -> "matte forehead", 「额头泛着油光」 -> 「额头干爽」) so a prop in the same sentence survives; only what the
rewrite cannot reach is removed sentence-wise."""
import re
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT), str(ROOT / "tools")]

from tools.h3_provider_prompt_renderer import apply_redo_revision  # noqa: E402
from tools.redo_prompt_revision import remove_conflicts  # noqa: E402

TALLY = ("Props: half of a dark ebony tally, its broken edge worn shiny, the character for marquis carved on the face "
         "and a scorch mark on the back; the tally is inside Chen Qi's sleeve.")
SHINE = re.compile(r"\b(?:glossy|glistening|dewy|shiny|oily|sweat\w*)\b|油光|出汗|湿润", re.I)


def test_a_shiny_prop_is_kept():
    text, removed = remove_conflicts(TALLY, ["skin_sheen"])
    assert text == TALLY and removed == []
    assert remove_conflicts("The lacquer table is glossy.", ["skin_sheen"])[0] == "The lacquer table is glossy."


def test_tally_survives_the_renderer_revision():
    revision = {"findings": ["skin_sheen"], "sentences": ["Keep skin matte."]}
    text, note = apply_redo_revision(TALLY, revision)
    assert text.startswith(TALLY + "\n")
    assert not any("removed" in change for change in note["changes"])


def test_skin_shine_never_survives():
    for line in ("Her skin looks glossy under the lamp.", "A shiny, oily face catches the light.",
                 "Sweat beads on his brow.", "His forehead glistening in the heat.", "她的脸上泛着油光。"):
        text, removed = remove_conflicts(line, ["skin_sheen"])
        assert removed and not SHINE.search(text), line


def test_sentences_the_rewrite_cannot_reach_are_still_removed():
    for line in ("Sweat beads on his brow.", "His forehead glistening in the heat."):
        text, removed = remove_conflicts(line, ["skin_sheen"])
        assert removed and not text.strip(), line


@pytest.mark.parametrize("phrase", [
    "oily skin", "glossy skin", "shiny skin", "oily forehead", "dewy face", "shiny nose",
    "glistening cheeks", "shiny hair", "Her skin is glossy and dewy", "His cheeks look shiny",
    "glossy black hair", "Her skin looks glossy under the lamp.", "A shiny, oily face catches the light.",
])
def test_skin_finish_rewritten(phrase):
    text, changes = remove_conflicts(phrase, ["skin_sheen"])
    assert "matte" in text.lower() and not SHINE.search(text)
    assert changes[0]["finding"] == "skin_sheen" and "rewritten" in changes[0]


@pytest.mark.parametrize("phrase,expected", [
    ("额头泛油光", "额头干爽"), ("额头泛着油光，手捧漆盒。", "额头干爽，手捧漆盒。"), ("湿润的皮肤", "干爽的皮肤"),
    ("她的脸上泛着油光。", "她的脸上干爽。"),
])
def test_zh_skin_finish_rewritten(phrase, expected):
    assert remove_conflicts(phrase, ["skin_sheen"])[0] == expected


def test_flawless_skin_rewritten_flawless_jade_kept():
    text, changes = remove_conflicts("皮肤光洁无瑕，完美无瑕的脸，手握完美无瑕的玉佩。",
                                     ["plate_is_photographic_not_illustrated"])
    assert text == "皮肤自然，自然的脸，手握完美无瑕的玉佩。"
    assert [c["finding"] for c in changes] == ["plate_is_photographic_not_illustrated"] * 2


@pytest.mark.parametrize("phrase", [
    "She holds a glossy lacquer box near her face.", "Wet stone steps glistening in rain.",
    "A polished bronze mirror with a shiny rim.", "A lamp-lit paper window, shiny with rain.",
    "Oily water reflects the lamp.", "The shiny face of a clock.", "A sheen on the face of a coin.",
    "Her hair-pin is shiny.", "漆盒表面泛油光，玉石完美无瑕。",
])
def test_object_finish_unchanged(phrase):
    assert remove_conflicts(phrase, ["skin_sheen", "plate_is_photographic_not_illustrated"]) == (phrase, [])


def test_mixed_sentence_preserves_both_objects():
    sentence = "She holds a glossy box against her oily forehead and raises a shiny mirror."
    text, changes = remove_conflicts(sentence, ["skin_sheen"])
    assert text == sentence.replace("oily", "matte")
    assert changes == [{"finding": "skin_sheen", "removed": "oily", "rewritten": "matte"}]


def test_sweat_on_forehead_leaves_water_untouched_and_capitalised():
    text, _ = remove_conflicts("Sweat on his forehead, sheen on the water.", ["skin_sheen"])
    assert text == "His forehead, sheen on the water."


def test_sentence_initial_matte_is_capitalised():
    assert remove_conflicts("Oily skin catches the lamp.", ["skin_sheen"])[0] == "Matte skin catches the lamp."
    assert remove_conflicts("Glossy black hair over a lacquer box.", ["skin_sheen"])[0] == \
        "Matte black hair over a lacquer box."


def test_matte_with_sweat_reads_naturally():
    text, _ = remove_conflicts("Her forehead is glistening with sweat; she lifts the bronze mirror.", ["skin_sheen"])
    assert text == "Her forehead is matte; she lifts the bronze mirror."
    assert remove_conflicts("Her face is shiny with sweat under the lamp.", ["skin_sheen"])[0] == \
        "Her face is matte under the lamp."


def test_protected_lines_are_never_rewritten():
    text = "@Image1 shows her oily face.\nA <d>my oily skin</d> line.\n【人物】额头泛着油光\nHer oily face.\n"
    out, changes = remove_conflicts(text, ["skin_sheen"])
    assert out == text.replace("Her oily face.", "Her matte face.")
    assert len(changes) == 1


def test_renderer_revision_rewrites_and_keeps_props():
    prompt = ("Shot 1: she raises a shiny bronze mirror to her oily face.\n"
              'Shot 2: <d>"My face is oily," she says.</d>\n')
    text, note = apply_redo_revision(prompt, {"findings": ["skin_sheen"], "sentences": ["Keep skin matte."]})
    assert "she raises a shiny bronze mirror to her matte face." in text
    assert '<d>"My face is oily," she says.</d>' in text
    assert {"finding": "skin_sheen", "removed": "oily", "rewritten": "matte"} in note["changes"]
