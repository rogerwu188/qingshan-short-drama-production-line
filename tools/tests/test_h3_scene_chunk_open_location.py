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

    def test_room_wording_is_unchanged(self):
        self.assertEqual(hc.ROOM_SIDE_FRAMING, ", seen across the room toward the side wall")
        self.assertEqual(hc._PLATE_NOTE["SIDE"], "the same empty room seen across toward the side wall")
        for text in (hc.OPEN_SIDE_FRAMING, hc.OPEN_PEOPLE_PLATE_NOTE, *hc._OPEN_PLATE_NOTE.values()):
            self.assertNotIn("room", text)
            self.assertNotIn("wall", text)


if __name__ == "__main__":
    unittest.main()
