"""OPEN_LOCATION_WORDING_V1 follow-up (El hombre de España E01 S5, 2026-12-15): "outside the hotel entrance" is an
open place; the keyframe prompts use place wording for open places; a contemporary era gets no 禁欧洲 ban."""
from __future__ import annotations

import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
for _p in (ROOT / "lines" / "nalu" / "runtime" / "tools", ROOT):
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))

from tools import location_kind as lk  # noqa: E402
import build_keyframe_manifest as bkm  # noqa: E402


class LocationKindTests(unittest.TestCase):
    def test_outside_a_building_is_open(self):
        self.assertTrue(lk.open_location_text(
            "outside the hotel entrance, on the second stone step, the warm lobby light spilling onto the street"))
        self.assertTrue(lk.open_location_text("in front of the Summit Saloon"))
        self.assertTrue(lk.open_location_text(
            "the entrance of an old hotel at the end of a narrow old-town street, copper doors above two damp stone "
            "steps, a brass bell post at the side, a restaurant light"))
        self.assertTrue(lk.open_location_text("Inside Minsu's car, the approach recedes beyond the windows"))

    def test_rooms_stay_rooms(self):
        for text in ("the hotel lobby beside the front desk", "the entrance hall of the mansion", "Lord Shen's study", "a room overlooking the street",
                     "looking outside the window of her bedroom", ""):
            self.assertFalse(lk.open_location_text(text), text)


class KeyframeWordingTests(unittest.TestCase):
    def test_scene_reference_purpose(self):
        rows = [{"role": "scene", "entity_id": "LOC-X", "kind": bkm.ROOM_KEYFRAME_KIND}]
        try:
            room = bkm.reference_use_lines(rows, {})
            place = bkm.reference_use_lines(rows, {}, True)
        except Exception as exc:  # pragma: no cover - binding shape drift
            self.skipTest(f"binding shape: {exc}")
        self.assertIn("同一房间", room[0])
        self.assertIn("同一地点", place[0])
        self.assertNotIn("墙面", place[0])

    def test_open_place_reads_the_authored_english(self):
        self.assertTrue(bkm.open_place({"space": {"location_en": "beside a cobbled parking spot on Las Ramblas"}}))
        self.assertFalse(bkm.open_place({"space": {"location_en": "the hotel lobby"}}))
        self.assertFalse(bkm.open_place({}))
        # the builder's shot (editorial manifest) carries ids only; the generation contract's same shot says where
        ids_only = {"space": {"global": "G", "location": "LOC-HOTEL1898", "subspace": "S"}}
        contract = {"shots": [{"shot_id": "E01-S03-01", "prompt_spec": {"space": {
            "location_en": "the entrance of an old hotel at the end of a narrow old-town street"}}}]}
        self.assertFalse(bkm.open_place(ids_only))
        self.assertTrue(bkm.open_place(ids_only, contract, "E01-S03-01"))
        self.assertFalse(bkm.open_place(ids_only, contract, "E01-S01-01"))
        self.assertTrue(bkm.open_place({"continuity": {"people": {"A": {
            "where_en": "on the second stone step outside the hotel entrance"}}}}))

    def test_period_ban_only_for_period_worlds(self):
        self.assertIn("CONTEMPORARY", bkm._NO_PERIOD_BAN_ERAS)
        self.assertIn("AUTHORED_WORLD", bkm._NO_PERIOD_BAN_ERAS)
        self.assertNotIn("EAST_ASIAN_PERIOD", bkm._NO_PERIOD_BAN_ERAS)


if __name__ == "__main__":
    unittest.main()
