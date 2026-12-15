"""OPEN_LOCATION_WORDING_V1 (El hombre de España E01, 2026-12-15): an outdoor chunk never gets "the room / the side
wall"; every indoor or unknown location keeps the room wording byte for byte."""
from __future__ import annotations

import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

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


if __name__ == "__main__":
    unittest.main()
