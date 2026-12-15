"""OPEN_LOCATION_WORDING_V1 (El hombre de España E01, 2026-12-15): an outdoor chunk never gets "the room / the side
wall"; every indoor or unknown location keeps the room wording byte for byte."""
from __future__ import annotations

import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from tools import h3_prompt_fit as fit  # noqa: E402
from tools import h3_scene_chunk as hc  # noqa: E402


def specs(location_en):
    return [{"space": {"location": "LOC-X", "location_en": location_en}}]


class OpenLocationTests(unittest.TestCase):
    def test_outdoor_place_is_open(self):
        self.assertTrue(hc.open_location(specs(
            "beside a cobbled parking spot on Las Ramblas, a wine-red 1960s two-door classic car parked below a stone "
            "step, a chipped flower bed on its left, white yachts moored far off in the port")))
        self.assertTrue(hc.open_location(specs("a dusty hill path above the town")))

    def test_indoor_or_unknown_keeps_the_room(self):
        self.assertFalse(hc.open_location(specs("the hotel lobby beside the front desk")))
        self.assertFalse(hc.open_location(specs("Lord Shen's study, the desk under the window")))
        self.assertFalse(hc.open_location(specs("")))
        self.assertFalse(hc.open_location([{}]))
        # an indoor cue wins over an outdoor one (a saloon on the hill path is a room)
        self.assertFalse(hc.open_location(specs("the Summit Saloon at the top of the hill path")))

    def test_the_real_input_is_the_english_setting(self):
        # El hombre de España E01: compiled specs carry only the location ids; the H3 English contract says the place
        ids_only = [{"space": {"global": "G", "location": "LOC-LASRAMBLAS-CAR", "subspace": "SUBSPACE-1"}}]
        las_ramblas = {"director_v2": {"setting": "The Las Ramblas car location has fixed reference objects in the "
                                                  "center foreground. Afternoon light filters through plane-tree "
                                                  "leaves onto the street"}}
        in_car = {"director_v2": {"setting": "Inside Minsu's car, the fixed interior reference objects are in the "
                                             "foreground and the southern approach recedes beyond the windows."}}
        hotel = {"director_v2": {"setting": "Hotel1898: foreground fixed reference objects declared within "
                                            "ZONE-HOTEL1898-1, a warm yellow pendant light"}}
        lobby = {"director_v2": {"setting": "The hotel lobby, the front desk in the foreground"}}
        self.assertFalse(hc.open_location(ids_only))
        self.assertTrue(hc.open_location(ids_only, las_ramblas))
        self.assertTrue(hc.open_location(ids_only, in_car))          # a vehicle is no room
        self.assertFalse(hc.open_location(ids_only, hotel))          # no cue either way: room wording kept
        self.assertFalse(hc.open_location(ids_only, lobby))
        self.assertFalse(hc.open_location(ids_only, {"director_v2": "not a dict"}))
        # the setting only describes the light; where the people stand says outside (VU-007)
        steps = [{"space": {"location": "LOC-HOTEL1898"}, "continuity": {"people": {"CHAR-HAN": {
            "where_en": "barefoot on the second stone step outside the hotel entrance"}}}}]
        light = {"director_v2": {"setting": "a warm yellow pendant light hangs at the entrance; and the streetlights "
                                            "are orange"}}
        self.assertTrue(hc.open_location(steps, light))

    def test_room_wording_is_unchanged(self):
        self.assertEqual(hc.ROOM_SIDE_FRAMING, ", seen across the room toward the side wall")
        self.assertEqual(hc._PLATE_NOTE["SIDE"], "the same empty room seen across toward the side wall")
        self.assertIn("room's fixed furnishings", hc.NO_NEW_OBJECTS)
        for text in (hc.OPEN_SIDE_FRAMING, hc.OPEN_PEOPLE_PLATE_NOTE, hc.OPEN_NO_NEW_OBJECTS,
                     *hc._OPEN_PLATE_NOTE.values()):
            self.assertNotIn("room", text)
            self.assertNotIn("wall", text)

    @staticmethod
    def bound_prompt(place_noun, sound=""):
        """A chunk whose location picture is bound (S6), one shot of every head form that names the picture."""
        cp = hc.ChunkPrompt(duration=8, look="live-action cinematic vertical drama", language="es",
                            setting="Las Ramblas beside the parked car", time_light="Afternoon light")
        cp.place_noun = place_noun
        cp.sound = sound
        cp.start_note = "Han beside the car"
        cp.plates = [{"angle": "MASTER", "picture": 2, "empty": True, "note": "the empty location"},
                     {"angle": "SIDE", "picture": 3, "empty": True, "note": "the same empty location from the side"}]
        cp.shots = [{"framing": "medium shot of Han", "plate": 2, "start": 0.0, "body": []},
                    {"framing": "close-up of Han", "plate": 2, "start": 3.0, "body": []},
                    {"framing": "wide shot of Han", "plate": 2, "start": 5.0, "time_cut": "", "body": []}]
        return cp

    def test_bound_pictures_of_an_open_place_name_no_room_and_no_wall(self):
        # El hombre de España E01 S6 VU-001 / VU-004 / VU-007 (2026-12-15)
        for extra in ({}, {"tail_start": True}, {"tail_start": True, "push": True}, {"tail_start": True, "pov": True}):
            cp = self.bound_prompt("place")
            cp.shots[0].update(extra)
            text = cp.render()
            self.assertNotRegex(text, r"(?i)\b(?:rooms?|walls?)\b")
            self.assertIn("Every shot is in the same place as <Picture 2>;", text)
            self.assertEqual(text.count(", the same place as <Picture 2>."), 3)
            self.assertIn("(place reference): fully_preserved - the same place, fixed features and light.", text)

    def test_bound_pictures_of_a_room_are_unchanged(self):
        text = self.bound_prompt("room").render()
        self.assertIn("Every shot is in the same room as <Picture 2>; the camera only looks in the directions these "
                      "pictures show, never at any other wall.", text)
        self.assertEqual(text.count(", the same room as <Picture 2>."), 3)
        self.assertIn("<Picture 3> (room reference): fully_preserved - the same walls, fixtures and light.", text)
        self.assertIn("Quiet room tone throughout.", text)

    def test_the_prompt_fit_drops_the_repeat_for_both_nouns(self):
        for noun in ("place", "room"):
            out = fit._shot_same_room(self.bound_prompt(noun).render())
            self.assertNotIn(f", the same {noun} as <Picture 2>.", out)
            self.assertIn(f"Every shot is in the same {noun} as <Picture 2>;", out)


class RenderUnitPlaceNounTests(unittest.TestCase):
    def test_silent_and_offscreen_lines_follow_the_place_noun(self):
        # El hombre de España E01 S6 follow-up to #636: render_unit's silent shot / still-present lines
        src = Path(hc.__file__).read_text(encoding="utf-8")
        for literal in ('"Nobody speaks; only the room is heard"', 'or "the room"', 'is still in the room"'):
            self.assertNotIn(literal, src)
        self.assertIn("only the {cp.place_noun} is heard", src)


if __name__ == "__main__":
    unittest.main()
