"""SKIN_SHEEN_SCOPE_V1 (焚骨宴 E12 VU-008, 2026-12-14): the skin_sheen redo correction removed the whole Props clause
of the ebony tally ("its broken edge worn shiny") -- shape, carving and scorch mark gone from the final prompt."""
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT), str(ROOT / "tools")]

from tools.redo_prompt_revision import remove_conflicts  # noqa: E402

TALLY = ("Props: half of a dark ebony tally, its broken edge worn shiny, the character for marquis carved on the face "
         "and a scorch mark on the back; the tally is inside Chen Qi's sleeve.")


def test_a_shiny_prop_is_kept():
    text, removed = remove_conflicts(TALLY, ["skin_sheen"])
    assert text == TALLY and removed == []
    assert remove_conflicts("The lacquer table is glossy.", ["skin_sheen"])[0] == "The lacquer table is glossy."


def test_skin_shine_is_still_removed():
    for line in ("Her skin looks glossy under the lamp.", "A shiny, oily face catches the light.",
                 "Sweat beads on his brow.", "His forehead glistening in the heat.", "她的脸上泛着油光。"):
        text, removed = remove_conflicts(line, ["skin_sheen"])
        assert removed and not text.strip(), line
