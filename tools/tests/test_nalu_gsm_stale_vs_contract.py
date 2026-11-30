#!/usr/bin/env python3
"""A rewritten script must not keep the old episode's scene->location bindings.

0899 E20 (2026-11-30): S2 generated the map for a first draft (yard / kiln hut), the script was then
rewritten to an underground chamber, and D-10 REUSED_EXISTING kept the old bindings while the gate
still passed.  ``gsm_scene_location_drift`` names those bindings so D-10 regenerates the map.
"""
from __future__ import annotations

import sys
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
TOOLS = REPO / "lines" / "nalu" / "runtime" / "tools"
if str(TOOLS) not in sys.path:
    sys.path.insert(0, str(TOOLS))

import nalu_pipeline as P  # noqa: E402


def _rows(*items):
    return [{"scene_id": s, "location_id": loc, "_p": p} for s, loc, p in items]


def _map(*items):
    rows = _rows(*items)
    return {"space_maps": [
        {"global_space_map_id": f"GSM-{p}", "scene_mappings": [r for r in rows if r["_p"] == p]}
        for p in ("A", "B")]}


class GsmDriftTest(unittest.TestCase):
    contract = {"scene_states": [
        {"scene_id": "E20-S01", "location_id": "LOC-UNDERGROUND-CHAMBER"},
        {"scene_id": "E20-S02", "location_id": "LOC-UNDERGROUND-CHAMBER"},
        {"scene_id": "E20-S05", "location_id": "LOC-DARK-LANE"},
    ]}

    def test_matching_map_has_no_drift(self):
        gsm = _map(("E20-S01", "LOC-UNDERGROUND-CHAMBER", "A"),
                   ("E20-S02", "LOC-UNDERGROUND-CHAMBER", "A"),
                   ("E20-S05", "LOC-DARK-LANE", "B"),
                   ("E19-S01", "LOC-NEW-YARD", "B"))
        self.assertEqual(P.gsm_scene_location_drift(self.contract, gsm, "E20"), [])

    def test_stale_binding_and_dropped_scene_are_drift(self):
        gsm = _map(("E20-S01", "LOC-NEW-YARD", "A"),
                   ("E20-S02", "LOC-UNDERGROUND-CHAMBER", "A"),
                   ("E20-S05", "LOC-DARK-LANE", "B"),
                   ("E20-S06", "LOC-NEW-YARD", "A"),
                   ("E19-S06", "LOC-NEW-YARD", "B"))
        self.assertEqual(P.gsm_scene_location_drift(self.contract, gsm, "E20"),
                         ["E20-S01:LOC-NEW-YARD!=LOC-UNDERGROUND-CHAMBER", "E20-S06:NOT_IN_CONTRACT"])

    def test_unbound_scene_or_empty_contract_is_not_drift(self):
        gsm = _map(("E20-S01", "LOC-UNDERGROUND-CHAMBER", "A"))
        self.assertEqual(P.gsm_scene_location_drift(self.contract, gsm, "E20"), [])
        self.assertEqual(P.gsm_scene_location_drift({}, gsm, "E20"), [])


if __name__ == "__main__":
    unittest.main()
